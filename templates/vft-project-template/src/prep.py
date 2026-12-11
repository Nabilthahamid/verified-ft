"""data/raw -> data/processed. Runs first inside Train, and again inside the server's replay.
Keep it repeatable: same input, same output. No random choices without VFT_SEED, no network."""
import json
import os

rows, seen = [], set()
with open("data/raw/data.jsonl", encoding="utf-8") as f:
    for line in f:
        if not line.strip():
            continue
        row = json.loads(line)
        if row["instruction"] not in seen:                  # drop exact duplicate questions
            seen.add(row["instruction"])
            rows.append({"instruction": row["instruction"], "output": row["output"]})

os.makedirs("data/processed", exist_ok=True)
with open("data/processed/train.jsonl", "w", encoding="utf-8", newline="\n") as f:
    for row in rows:
        f.write(json.dumps(row, sort_keys=True) + "\n")
print(f"prep: {len(rows)} rows")
