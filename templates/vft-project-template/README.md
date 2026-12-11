# Verified fine-tuning project

Open this folder in VS Code and run **Verified FT: Train**.

Change these for your own project:

| File | What to change |
|---|---|
| `vft.json` | the project name, the base model (repo and full 40-character commit), the commands |
| `configs/train.yaml` | training settings |
| `data/raw/`, `src/prep.py` | your data and how it is processed |
| `src/train.py` | your training method |
| `data/DATASET.md` | where your data came from |

Rules the training code must follow: read the base model from `VFT_BASE_MODEL`, take all randomness from `VFT_SEED`,
write only inside `VFT_OUTPUT_DIR` (final result in `final/`, only `.safetensors`, `.json`, `.jsonl`), no network.

File names use lowercase letters, digits, `-` and `_`.

The example uses the small test model `local/signs-tiny`. It must be in the model store on your PC and on the server:
`python -m common.model_store add local/signs-tiny 0000000000000000000000000000000000000001 PATH_TO_models/signs-tiny`
