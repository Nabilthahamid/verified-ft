"""Download the four benchmarks at pinned revisions and freeze the 80 capability items (common/capability.py).

  python research/ccog_ccai_experiment/scripts/prepare_capability.py
Writes data/processed/capability_items.json and protocol/capability_manifest.json."""
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
EXP = HERE.parent
sys.path.insert(0, str(EXP.parent.parent))
from common import capability as cap  # noqa: E402
from common.ccai import sha256_file  # noqa: E402

SOURCES = {
    "mmlu": ("cais/mmlu", "c30699e8356da336a370243923dbaf21066bb9fe", "all/test-00000-of-00001.parquet", "MIT",
             "Hendrycks, D. et al. (2021). Measuring Massive Multitask Language Understanding. ICLR 2021."),
    "gsm8k": ("openai/gsm8k", "740312add88f781978c0658806c59bc2815b9866", "main/test-00000-of-00001.parquet", "MIT",
              "Cobbe, K. et al. (2021). Training Verifiers to Solve Math Word Problems. arXiv:2110.14168."),
    "ifeval": ("google/IFEval", "966cd89545d6b6acfd7638bc708b98261ca58e84", "ifeval_input_data.jsonl", "Apache-2.0",
               "Zhou, J. et al. (2023). Instruction-Following Evaluation for Large Language Models. arXiv:2311.07911."),
    "humaneval": ("openai/openai_humaneval", "7dce6050a7d6d172f3cc5c32aa97f52fa1a2e544",
                  "openai_humaneval/test-00000-of-00001.parquet", "MIT",
                  "Chen, M. et al. (2021). Evaluating Large Language Models Trained on Code. arXiv:2107.03374."),
}


def rows(path):
    if path.endswith(".jsonl"):
        with open(path, encoding="utf-8") as f:
            return [json.loads(line) for line in f if line.strip()]
    import pyarrow.parquet as pq
    return pq.read_table(path).to_pylist()


def main():
    from huggingface_hub import hf_hub_download
    folder = EXP / "external" / "benchmarks"
    tables, man = {}, {}
    for task, (repo, rev, name, lic, cite) in SOURCES.items():
        path = hf_hub_download(repo, name, repo_type="dataset", revision=rev, local_dir=str(folder / task))
        tables[task] = rows(path)
        man[task] = {"repo": repo, "revision": rev, "file": name, "sha256": sha256_file(path), "rows": len(tables[task]),
                     "license": lic, "citation": cite}
    items = cap.build_items(tables["mmlu"], tables["gsm8k"], tables["ifeval"], tables["humaneval"])
    out = EXP / "data" / "processed"
    out.mkdir(parents=True, exist_ok=True)
    (out / "capability_items.json").write_text(json.dumps(items, indent=1, ensure_ascii=False), encoding="utf-8")
    man = {"sources": man, "seed": cap.SEED, "per_task": cap.PER_TASK, "items": len(items),
           "items_sha256": cap.items_hash(items), "ifeval_supported_types": sorted(cap.CHECKS),
           "composite": "equal-weight mean of the four task accuracies, fixed before any model was scored"}
    (EXP / "protocol").mkdir(exist_ok=True)
    (EXP / "protocol" / "capability_manifest.json").write_text(json.dumps(man, indent=1), encoding="utf-8")
    print(json.dumps({k: man[k] for k in ("items", "items_sha256")}, indent=1),
          {t: sum(i["task"] == t for i in items) for t in cap.TASKS})


if __name__ == "__main__":
    main()
