# Folder structure and file names (universal, for any LLM fine-tune)

Date: 2026-12-10. Goes with PLAN v2. Names marked **(existing)** come from your build summary and tests. Claude Code must check them against the real code before it renames or adds anything.

---

## 1. The idea

One folder = one fine-tuning project. The layout is the same for every model and every method (LoRA, QLoRA, full fine-tune, anything else). Only two files change from project to project: `vft.json` and `configs/train.yaml`. The base model is never stored in the folder. It is named in `vft.json` by Hugging Face repo and exact commit.

## 2. The project folder (what the user opens in VS Code)

```
my-finetune/
├── vft.json                 the one file the system reads. Required
├── README.md                notes for humans: goal, how to run
├── requirements.txt         exact library versions (name==version)
├── .gitignore
├── configs/
│   └── train.yaml           training settings: learning rate, epochs, batch size, LoRA rank...
├── data/
│   ├── DATASET.md           where the data came from, licence, what was done to it
│   ├── raw/                 original data, never edited (or empty if it is a Hugging Face dataset)
│   └── processed/           what training reads (made by src/prep.py)
├── src/
│   ├── prep.py              raw -> processed. Optional. Runs first inside Train
│   └── train.py             the training script. Required. Any method
├── outputs/                 written by training. Not locked at the start
│   ├── log.jsonl            (existing) one JSON line per step: step, loss, time
│   ├── checkpoints.jsonl    (existing) one line per checkpoint: step, folder, hash
│   ├── ckpt_000050/         (existing naming) one folder per checkpoint, 6-digit step
│   ├── final/               the final result. LoRA: adapter files. Full fine-tune: the weights
│   ├── manifest.json        (existing) file list and hashes, written by the system
│   └── metrics.json         your own metrics. Shown as "user supplied, not checked"
└── .vft/                    written by the extension: run id, state, marker. Never edit
```

## 3. What happens to each part

| Path | Locked at Train | Uploaded to IPFS | Notes |
|---|---|---|---|
| `vft.json` | yes | yes | Settings and sources |
| `requirements.txt` | yes | yes | Compared with the software check |
| `configs/` | yes | yes | |
| `src/` | yes | yes | Code allow-list: `.py .json .yaml .toml .txt` |
| `data/DATASET.md` | yes | yes | Locked so the origin note can not be changed later |
| `data/raw/` | yes, if present | yes (cap about 200 MB in total with `processed/`) | Over the cap: use a Hugging Face source instead |
| `data/processed/` | yes | yes | |
| `outputs/` | no | during the run | Hashes go on the chain when each file appears |
| `.vft/` | no | no | System files |
| `.env*`, `*.pem`, `*.key`, `id_*`, `.netrc`, tokens | skipped | never | A run that needs them fails at replay |
| `.git/`, model weights, symlinks, files over the size limit | skipped | never | Symlink: the target hash is recorded |

Result files must be `.safetensors`, `.json` or `.jsonl`. No `.bin`, `.pt`, `.pkl` or any pickle format, because the server never loads pickles from users.

## 4. `vft.json`

```json
{
  "schema": 1,
  "name": "my-model-lora-v1",
  "base_model": { "hf_repo": "org/model-name", "commit": "<full 40-character commit>" },
  "method": "lora",
  "dataset": {
    "kind": "processed",
    "path": "data/processed",
    "raw": { "hf_repo": "org/dataset-name", "commit": "<full commit>" },
    "prep_code": "src/prep.py"
  },
  "prep": { "command": "python src/prep.py" },
  "train": { "command": "python src/train.py --config configs/train.yaml" },
  "outputs": { "dir": "outputs", "final": "outputs/final" },
  "limits": { "max_minutes": 120 }
}
```

| Field | Meaning |
|---|---|
| `base_model` | Hugging Face repo and exact commit. The server downloads this version for replay. Local or private base models are not supported in version 1 |
| `method` | A label shown on the site (`lora`, `qlora`, `full`, `other`). It does not change how the system works |
| `dataset.kind` | `raw` or `processed`. Missing means `processed_unverified` |
| `dataset.raw` | The source of the raw data: a Hugging Face repo and commit, or `{ "path": "data/raw" }` |
| `prep.command` | Optional. Runs before training, inside the recorded run |
| `train.command` | The command Train runs. The only entry point |
| `limits.max_minutes` | The run closes after this time |

The extension sets two environment variables when it runs the commands. These names are proposed. Check them against the existing client:
- `VFT_SEED`: the seed made by the server after the lock. The training code must use it.
- `VFT_OUTPUT_DIR`: where to write results (`outputs`).

## 5. Rules for names

1. Lowercase letters, digits, `-` and `_` only. No spaces or accents. Dots only for the file ending.
2. One entry script for training: `src/train.py`. Helper files go in `src/` too.
3. Never name a file like a secret (`.env`, `*.key`, `*.pem`, `id_*`).
4. Write results only inside `outputs/`. Anything written elsewhere is not recorded.
5. Checkpoint folders: `ckpt_` + 6-digit step, for example `ckpt_000050`.
6. Do not put the base model, caches (`.cache/`, `__pycache__/`) or virtual environments (`.venv/`) in the folder. They are skipped, and the folder stays small.

## 6. The system repository (your code), with new file names

```
verified-ft/
├── README.md
├── PLAN.md                   plan v2
├── STRUCTURE.md              this file
├── common/
│   ├── hashing.py            (existing)
│   ├── crypt.py              (existing)
│   ├── cmd.py                (existing)
│   ├── chainrecord.py        (existing)
│   ├── filters.py            (existing) fixed filter menu
│   ├── project_schema.py     NEW: checks vft.json
│   ├── states.py             NEW: run and verdict states in one place
│   └── env_fingerprint.py    NEW: OS, GPU, PyTorch, CUDA, library versions
├── client/
│   ├── cli.py                (existing)
│   ├── collect.py            (existing) file list, skips secrets
│   ├── tail.py               (existing) log tail
│   ├── window.py             (existing)
│   ├── lock_rules.py         NEW: allow-list, skip-list, size limits in one place
│   └── alarms.py             NEW: outside-Train, edits during a run, sleep or clock jump
├── trainer/
│   └── train.py              (existing) the built-in LoRA recipe
├── server/
│   ├── replay.py             (existing)
│   ├── drand.py              (existing)
│   ├── web/                  (existing) read-only website
│   ├── ipfs_store.py         NEW: add, pin, unpin, gc with real Kubo
│   ├── janitor.py            NEW: 7-day expiry and unpinning of replaced runs
│   ├── replay_queue.py       NEW: one replay at a time
│   └── jail/                 NEW: the replay jail for user code (hardest part)
├── chain/
│   ├── RunRecord.sol         (existing)
│   └── compile.js            (existing)
├── extension/
│   ├── package.json
│   └── src/
│       ├── extension.ts      entry point
│       ├── train.ts          the Train action
│       ├── alarms.ts         the alarm signals
│       ├── rules.ts          the rules of use screen
│       └── panel.ts          side panel and status bar
├── templates/
│   └── vft-project-template/ the starter folder for users (a zip is provided with this file)
└── tests/                    one test file per area: test_lock_rules.py, test_alarms.py, test_janitor.py ...
```

## 7. Not supported in version 1

- A base model stored in the folder, or a private base model.
- Notebooks as the training entry.
- More than one training entry, or more than one GPU.
- Resume from a checkpoint.
- Secrets in the folder.

## 8. This structure is required (the checks)

Every user must follow it. The extension checks it when Train is pressed and shows a list of problems. The server checks the same rules again on the locked file list, because a user can write another client. A project that fails is refused with the state `structure_invalid`. It is not a reject, nothing is locked, and it does not count against the user.

1. `vft.json` exists, `schema` is `1`, and these fields are present: `name`, `base_model` (`hf_repo`, `commit`), `method`, `dataset` (`kind`, `path`), `train` (`command`), `outputs` (`dir`, `final`).
2. `base_model.commit` and every other commit are full 40-character hashes. A branch name or a tag is refused.
3. These files exist: `vft.json`, `requirements.txt`, `data/DATASET.md`, and the script named in `train.command` (inside `src/`). If `prep.command` is set, its script exists too.
4. `data/processed/` exists, or the `prep` step creates it. `dataset.kind` is `raw` or `processed`.
5. `outputs/` is empty at Train. The extension offers to clear it. It never deletes anything without asking.
6. Names use only lowercase letters, digits, `-` and `_` (dots only for the file ending). No spaces, no accents, no secret-like names.
7. No weight, model, array or pickle files (`.bin`, `.pt`, `.pkl`, `.ckpt`, `.npy`, `.npz`, `.h5`, `.onnx`, `.gguf`, `.joblib` and similar) anywhere. `.safetensors` only inside `outputs/`. Files in `data/`, `src/` and `configs/` that are almost all base64 or hexadecimal text, or that hold a line of 200,000 characters or more made only of numbers, are refused too. Write data as plain records (`.jsonl`, `.csv`). This is a speed bump: it cannot stop every way of hiding a model.
8. Training commands run only the files inside `src/`. The command may not use `cd ..`, absolute paths, or `http` addresses.
9. Total size is under the caps: about 200 MB for `data/` and the size limit per code file.
10. The result is written to `outputs/final/` (and `.safetensors`, `.json`, `.jsonl` only). Anything written outside `outputs/` is ignored and flagged.

These ten checks live in one file, `client/lock_rules.py`, and the server imports the same file, so both sides always agree. Write one test for each check.
