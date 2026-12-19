# Shared-model project (Qwen2.5-0.5B-Instruct)

Every team fine-tunes the same shared model. This folder is a ready example: it teaches the model to answer
questions about V-AIS. A run takes a few minutes on one GPU.

1. Point the project at the active version of the shared model and download it (needs your member token):
   `VFT_SERVER=https://... VFT_TOKEN=... python -m client.model use .`
2. Open this folder in VS Code and run **Verified FT: Train**. Then Submit on the website.
3. If the run is accepted, your team may propose it as the next version:
   `python -m client.model propose RUN_ID` (needs your token and your team key from `python -m client.gov keygen`).
4. The teams vote: `python -m client.model vote ID yes`. If it passes, the server activates it by itself,
   and every team trains on the new version from then on.

Check a version yourself: `python -m client.model rebuild N` rebuilds version N from version N-1 and the voted adapter.

| File | What to change |
|---|---|
| `data/raw/data.jsonl` | your questions and answers (`instruction`, `output`) |
| `data/DATASET.md` | where your data came from, and its licence |
| `configs/train.yaml` | training settings |
| `src/train.py` | your training method (the result must stay a plain LoRA adapter: `adapter.safetensors` and `adapter_config.json` in `final/`, or it cannot become a version) |

Rules the training code must follow: read the base model from `VFT_BASE_MODEL`, take all randomness from `VFT_SEED`,
write only inside `VFT_OUTPUT_DIR`, no network. The model is under the Apache 2.0 licence; so is every voted version.
