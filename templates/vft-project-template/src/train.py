"""LoRA training for the shared model (Qwen2.5-0.5B-Instruct or a later selected version). Each example is written in the
model's own chat format, the same format the served model is asked in. Keep these rules, or the replay cannot match:
  * the base model is the folder in VFT_BASE_MODEL
  * all randomness comes from VFT_SEED
  * write results only inside VFT_OUTPUT_DIR; the final result goes in VFT_OUTPUT_DIR/final
  * deterministic GPU settings, no network, no data-loader worker processes"""
import argparse, hashlib, json, os, sys

os.environ.setdefault("CUBLAS_WORKSPACE_CONFIG", ":4096:8")      # must be set before the GPU is used
os.environ.setdefault("HF_DEACTIVATE_ASYNC_LOAD", "1")
os.environ.setdefault("USE_HUB_KERNELS", "NO")
os.environ.setdefault("HF_HUB_OFFLINE", "1")
import torch
import yaml
from peft import LoraConfig, get_peft_model
from safetensors.torch import save_file
from transformers import AutoModelForCausalLM, AutoTokenizer

args = argparse.ArgumentParser()
args.add_argument("--config", required=True)
with open(args.parse_args().config) as f:
    cfg = yaml.safe_load(f)
seed, out, base = os.environ["VFT_SEED"], os.environ["VFT_OUTPUT_DIR"], os.environ["VFT_BASE_MODEL"]
device = "cuda" if torch.cuda.is_available() else "cpu"

torch.use_deterministic_algorithms(True)
torch.backends.cudnn.deterministic, torch.backends.cudnn.benchmark = True, False
torch.backends.cuda.matmul.allow_tf32 = torch.backends.cudnn.allow_tf32 = False
torch.manual_seed(int(seed[:15], 16))

tok = AutoTokenizer.from_pretrained(base)
if tok.pad_token_id is None:
    tok.pad_token = tok.eos_token
model = AutoModelForCausalLM.from_pretrained(base, torch_dtype=torch.float32, attn_implementation="eager")
model = get_peft_model(model, LoraConfig(r=cfg["lora_r"], lora_alpha=cfg["lora_alpha"], lora_dropout=0.0,
                                         target_modules=list(cfg["target_modules"]), task_type="CAUSAL_LM"))
model.to(device).train()
params = [(n, p) for n, p in model.named_parameters() if p.requires_grad]
opt = torch.optim.AdamW([p for _, p in params], lr=cfg["lr"], weight_decay=0.0)

with open("data/processed/train.jsonl", encoding="utf-8") as f:
    rows = [json.loads(line) for line in f if line.strip()]
rows = [rows[i] for i in sorted(range(len(rows)), key=lambda i: hashlib.sha256(f"{seed}:{i}".encode()).hexdigest())]


def encode(row):
    text = tok.apply_chat_template([{"role": "user", "content": row["instruction"]}], tokenize=False, add_generation_prompt=True)
    prompt = tok(text, add_special_tokens=False)["input_ids"]
    answer = tok(row["output"], add_special_tokens=False)["input_ids"] + [tok.eos_token_id]
    return (prompt + answer)[: cfg["max_len"]], ([-100] * len(prompt) + answer)[: cfg["max_len"]]


data = [encode(r) for r in rows]
os.makedirs(out, exist_ok=True)
steps, size = cfg["steps"], cfg["batch_size"]
with open(os.path.join(out, "log.jsonl"), "w", newline="\n") as log:
    for step in range(1, steps + 1):
        items = [data[((step - 1) * size + k) % len(data)] for k in range(size)]
        n = max(len(i) for i, _ in items)
        ids = torch.full((size, n), tok.pad_token_id, dtype=torch.long)
        lab = torch.full((size, n), -100, dtype=torch.long)
        att = torch.zeros((size, n), dtype=torch.long)
        for r, (i, l) in enumerate(items):
            ids[r, : len(i)], lab[r, : len(l)], att[r, : len(i)] = torch.tensor(i), torch.tensor(l), 1
        loss = model(input_ids=ids.to(device), attention_mask=att.to(device), labels=lab.to(device)).loss
        loss.backward()
        torch.nn.utils.clip_grad_norm_([p for _, p in params], 1.0)
        opt.step()
        opt.zero_grad(set_to_none=True)
        log.write(json.dumps({"step": step, "loss": loss.item()}) + "\n")
        log.flush()

final = os.path.join(out, "final")
os.makedirs(final, exist_ok=True)
save_file({n: p.detach().cpu().contiguous() for n, p in params}, os.path.join(final, "adapter.safetensors"))
with open(os.path.join(final, "adapter_config.json"), "w", newline="\n") as f:        # nothing machine-specific in here
    json.dump({"peft_type": "LORA", "r": cfg["lora_r"], "lora_alpha": cfg["lora_alpha"],
               "target_modules": list(cfg["target_modules"])}, f, sort_keys=True)
print("training finished")
sys.stdout.flush()
os._exit(0)          # skips interpreter shutdown, which can crash on some Windows setups after the GPU was used
