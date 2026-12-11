"""Turn the sign-language digit images (data/0 ... data/9, one folder per digit) into a small text task for the
verified fine-tuning software, and build a tiny base model for it.

  python scripts/make_signs.py [--size 16] [--levels 8] [--pretrain-steps 700]

Each image becomes one row: {"instruction": "Sign language hand image 16x16, brightness 0-7: <rows joined by />. Which digit is shown?",
"output": "<digit>"}. Splits per digit, by hand/angle group so near-identical frames never cross splits: 40 images pretrain the base model,
20 are the fixed fine-tuning dataset (the file the software trains on), 10 are a test set the software never sees.

Writes: data/signs/pretrain.jsonl, data/signs/fixed_dataset.jsonl, data/signs/test.jsonl, models/signs-tiny/ (a char-level
tokenizer + a small Llama pretrained from scratch on pretrain.jsonl). The base model is deliberately weak: this is a test bed
for the software, not a sign-language product."""
import argparse, glob, json, os, random, sys
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, "..")
sys.path.insert(0, ROOT)


def image_text(path, size, levels):
    from PIL import Image
    im = Image.open(path).convert("L").resize((size, size), Image.BOX)
    px = list(im.getdata())
    rows = ["".join(str(min(levels - 1, p * levels // 256)) for p in px[r * size:(r + 1) * size]) for r in range(size)]
    return "/".join(rows)


def build_rows(data_dir, size, levels):
    split = {"pretrain": [], "fixed_dataset": [], "test": []}
    for digit in range(10):
        groups = {}                                                  # 5 frames of one hand and angle stay together
        for f in sorted(glob.glob(os.path.join(data_dir, str(digit), "*.jp*g"))):
            groups.setdefault(os.path.basename(f).rsplit("_seg_", 1)[0], []).append(f)
        keys = sorted(groups)
        random.Random(1000 + digit).shuffle(keys)
        take = lambda ks: [f for k in ks for f in groups[k]]
        n = len(keys)                                                # 14 groups per digit: 8 / 4 / 2
        parts = {"pretrain": take(keys[:n * 4 // 7]), "fixed_dataset": take(keys[n * 4 // 7:n * 6 // 7]), "test": take(keys[n * 6 // 7:])}
        for name, fs in parts.items():
            for f in fs:
                split[name].append({"instruction": f"Sign language hand image {size}x{size}, brightness 0-{levels - 1}: "
                                                   f"{image_text(f, size, levels)}. Which digit is shown?", "output": str(digit)})
    for rows in split.values():
        random.Random(7).shuffle(rows)
    return split


def make_tokenizer(model_dir):
    from tokenizers import Tokenizer, models, pre_tokenizers, decoders
    from transformers import PreTrainedTokenizerFast
    alpha = pre_tokenizers.ByteLevel.alphabet()
    vocab = {"<pad>": 0, "<eos>": 1, "<unk>": 2}
    for c in sorted(alpha):
        vocab[c] = len(vocab)
    tk = Tokenizer(models.BPE(vocab=vocab, merges=[], unk_token="<unk>"))     # no merges: one token per character
    tk.pre_tokenizer = pre_tokenizers.ByteLevel(add_prefix_space=False); tk.decoder = decoders.ByteLevel()
    fast = PreTrainedTokenizerFast(tokenizer_object=tk, eos_token="<eos>", pad_token="<pad>", unk_token="<unk>")
    fast.save_pretrained(model_dir)
    return fast


def pretrain(rows, model_dir, steps):
    import torch
    from transformers import LlamaConfig, LlamaForCausalLM
    from trainer.train import encode, batch_tensors
    tok = make_tokenizer(model_dir)
    torch.manual_seed(0)
    cfg = LlamaConfig(vocab_size=len(tok), hidden_size=96, intermediate_size=192, num_hidden_layers=3, num_attention_heads=4,
                      num_key_value_heads=4, max_position_embeddings=512, tie_word_embeddings=False)
    model = LlamaForCausalLM(cfg).train()
    data = [encode(tok, r, 512) for r in rows]
    opt = torch.optim.AdamW(model.parameters(), lr=2e-3, weight_decay=0.01)
    rng = random.Random(0)
    for step in range(1, steps + 1):
        for g in opt.param_groups:
            g["lr"] = 2e-3 * (1 - (step - 1) / steps)
        ids, lab, att = batch_tensors(rng.sample(data, 16), tok.pad_token_id)
        loss = model(input_ids=ids, attention_mask=att, labels=lab).loss
        loss.backward(); torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0); opt.step(); opt.zero_grad()
        if step % 100 == 0:
            print(f"pretrain step {step} loss {loss.item():.3f}", flush=True)
    model.save_pretrained(model_dir)


def main():
    a = argparse.ArgumentParser()
    a.add_argument("--data-dir", default=os.path.join(ROOT, "data")); a.add_argument("--size", type=int, default=16)
    a.add_argument("--levels", type=int, default=8); a.add_argument("--pretrain-steps", type=int, default=700)
    a.add_argument("--model-dir", default=os.path.join(ROOT, "models", "signs-tiny"))
    a = a.parse_args()
    split = build_rows(a.data_dir, a.size, a.levels)
    out = os.path.join(a.data_dir, "signs"); os.makedirs(out, exist_ok=True)
    for name, rows in split.items():
        with open(os.path.join(out, f"{name}.jsonl"), "w", newline="\n") as f:
            f.write("\n".join(json.dumps(r) for r in rows) + "\n")
        print(name, len(rows), "rows")
    os.makedirs(a.model_dir, exist_ok=True)
    pretrain(split["pretrain"], a.model_dir, a.pretrain_steps)


if __name__ == "__main__":
    main()
