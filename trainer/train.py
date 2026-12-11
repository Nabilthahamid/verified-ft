"""Fixed LoRA trainer.
Same model + same rows + same seed + same settings + same machine and software => same checkpoint hashes.
Run:  python trainer/train.py --model-dir MODEL --data data.jsonl --rows rows.txt --seed HEX --out RUNDIR
"""
import argparse, hashlib, json, os, platform, sys
os.environ.setdefault("CUBLAS_WORKSPACE_CONFIG", ":4096:8")   # must be set before the GPU is used
os.environ.setdefault("HF_DEACTIVATE_ASYNC_LOAD", "1")      # load weights in one thread: no worker threads (they crash Python 3.15 on Windows)
os.environ.setdefault("USE_HUB_KERNELS", "NO")                # never download kernels: only the locked trainer file runs, and results must not depend on them
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import torch
from safetensors.torch import save_file
from common.hashing import sha, tensors_hash
from transformers import AutoModelForCausalLM, AutoTokenizer
from peft import LoraConfig, get_peft_model

TEMPLATE = "### Instruction:\n{instruction}\n### Response:\n"          # fixed on purpose
FORBIDDEN = ("### Instruction:", "### Response:")                      # control words a row may not contain


def order_rows(row_ids, seed_hex):
    """Sort by a hash of (seed, row number): the same order on every Python version."""
    return sorted(row_ids, key=lambda i: sha(f"{seed_hex}:{i}".encode()))


def load_rows(data_path, rows_path):
    with open(data_path, "rb") as f:
        lines = f.read().splitlines()
    ids = sorted({int(x) for x in open(rows_path).read().split()})
    if ids and (ids[0] < 0 or ids[-1] >= len(lines)):
        raise ValueError("row number out of range")
    return lines, ids


def encode(tok, rec, max_len):
    for field in ("instruction", "output"):
        if any(w in rec[field] for w in FORBIDDEN):
            raise ValueError("row contains a control word")
    prompt = tok(TEMPLATE.format(instruction=rec["instruction"]), add_special_tokens=False)["input_ids"]
    answer = tok(rec["output"], add_special_tokens=False)["input_ids"] + [tok.eos_token_id]
    ids = prompt + answer
    if len(ids) > max_len:
        raise ValueError("row is longer than max_len")
    return ids, [-100] * len(prompt) + answer                          # score only the answer


def batch_tensors(items, pad_id):
    n = max(len(i) for i, _ in items)
    ids = torch.full((len(items), n), pad_id, dtype=torch.long)
    lab = torch.full((len(items), n), -100, dtype=torch.long)
    att = torch.zeros((len(items), n), dtype=torch.long)
    for r, (i, l) in enumerate(items):
        ids[r, :len(i)], lab[r, :len(l)], att[r, :len(i)] = torch.tensor(i), torch.tensor(l), 1
    return ids, lab, att


def main():
    a = argparse.ArgumentParser()
    a.add_argument("--model-dir", required=True); a.add_argument("--data", required=True)
    a.add_argument("--rows", required=True); a.add_argument("--seed", required=True)
    a.add_argument("--out", required=True)
    a.add_argument("--steps", type=int, default=0, help="0 = one pass over the rows")
    a.add_argument("--batch-size", type=int, default=4); a.add_argument("--lr", type=float, default=2e-4)
    a.add_argument("--lora-r", type=int, default=8); a.add_argument("--lora-alpha", type=int, default=16)
    a.add_argument("--target-modules", default="q_proj,v_proj")
    a.add_argument("--max-len", type=int, default=512); a.add_argument("--ckpt-every", type=int, default=50)
    a.add_argument("--device", default="cuda" if torch.cuda.is_available() else "cpu")
    a = a.parse_args()
    os.makedirs(a.out, exist_ok=False)                                  # a run folder is never reused

    torch.use_deterministic_algorithms(True)
    torch.backends.cudnn.deterministic, torch.backends.cudnn.benchmark = True, False
    torch.backends.cuda.matmul.allow_tf32 = torch.backends.cudnn.allow_tf32 = False
    torch.manual_seed(int(a.seed[:15], 16))                             # used by the LoRA starting values

    tok = AutoTokenizer.from_pretrained(a.model_dir)
    if tok.pad_token_id is None:
        tok.pad_token = tok.eos_token
    model = AutoModelForCausalLM.from_pretrained(a.model_dir, torch_dtype=torch.float32, attn_implementation="eager")
    model = get_peft_model(model, LoraConfig(r=a.lora_r, lora_alpha=a.lora_alpha, lora_dropout=0.0,
                                             target_modules=a.target_modules.split(","), task_type="CAUSAL_LM"))
    model.to(a.device).train()
    params = [(n, p) for n, p in model.named_parameters() if p.requires_grad]
    opt = torch.optim.AdamW([p for _, p in params], lr=a.lr, weight_decay=0.0)

    lines, ids = load_rows(a.data, a.rows)
    order = order_rows(ids, a.seed)
    data = [encode(tok, json.loads(lines[i]), a.max_len) for i in order]
    total = a.steps or max(1, len(data) // a.batch_size)
    sched = torch.optim.lr_scheduler.LambdaLR(opt, lambda s: 1.0 - s / total)

    settings = {k: v for k, v in vars(a).items() if k not in ("out", "device")}
    manifest = {"settings": settings, "data_sha256": sha(b"\n".join(lines)),
                "rows_sha256": sha(",".join(map(str, ids)).encode()), "seed": a.seed, "total_steps": total,
                "env": {"torch": torch.__version__, "python": platform.python_version(),
                        "cuda": torch.version.cuda, "device": a.device,
                        "gpu": torch.cuda.get_device_name(0) if a.device == "cuda" else None},
                "checkpoints": []}
    log = open(os.path.join(a.out, "log.jsonl"), "w")
    ckl = open(os.path.join(a.out, "checkpoints.jsonl"), "w")        # one line per checkpoint, written as it happens

    for step in range(1, total + 1):
        start = ((step - 1) * a.batch_size) % len(data)                 # data position = step number
        items = [data[(start + k) % len(data)] for k in range(a.batch_size)]
        ids_t, lab_t, att_t = (t.to(a.device) for t in batch_tensors(items, tok.pad_token_id))
        loss = model(input_ids=ids_t, attention_mask=att_t, labels=lab_t).loss
        loss.backward()
        torch.nn.utils.clip_grad_norm_([p for _, p in params], 1.0)
        opt.step(); sched.step(); opt.zero_grad(set_to_none=True)
        log.write(json.dumps({"step": step, "loss": loss.item()}) + "\n"); log.flush()    # flushed so the Start window can send it live
        if step % a.ckpt_every == 0 or step == total:
            ad = tensors_hash([(n, p) for n, p in params])
            st = [(f"{n}.{k}", v.reshape(-1) if v.dim() == 0 else v) for n, p in params for k, v in opt.state[p].items()]
            op = tensors_hash(st)
            d = os.path.join(a.out, f"ckpt_{step:06d}"); os.makedirs(d)
            save_file({n: p.detach().cpu().contiguous() for n, p in params}, os.path.join(d, "adapter.safetensors"))
            save_file({n: v.detach().cpu().contiguous() for n, v in st}, os.path.join(d, "optimizer.safetensors"))
            manifest["checkpoints"].append({"step": step, "adapter": ad, "optimizer": op,
                                            "checkpoint": sha(f"{step}|{ad}|{op}".encode())})
            ckl.write(json.dumps(manifest["checkpoints"][-1], sort_keys=True) + "\n"); ckl.flush()
    log.close(); ckl.close()
    manifest["final_adapter_hash"] = manifest["checkpoints"][-1]["adapter"]
    with open(os.path.join(a.out, "manifest.json"), "w") as f:
        json.dump(manifest, f, indent=1, sort_keys=True)
    print("final adapter hash:", manifest["final_adapter_hash"])


if __name__ == "__main__":
    main()
    sys.stdout.flush(); sys.stderr.flush()
    os._exit(0)          # everything is written and closed; skips interpreter teardown, which crashes (access violation) on Python 3.15 for Windows
