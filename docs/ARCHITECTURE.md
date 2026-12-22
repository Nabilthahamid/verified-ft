# How V-AIS works

Inputs and verdicts are recorded on a blockchain, and checking is automatic. This page explains the parts, one run
from start to verdict, the project folder every user must follow, and what the system shows and does not show.
How to install and use it: [README.md](../README.md).

## The parts

| Part | Runs on | Folder | Job |
|---|---|---|---|
| VS Code extension | user's PC | `extension/` | the Train and Cancel actions, the side panel, the alarms |
| Client | user's PC | `client/` | checks the project, sends it, trains on a private copy, streams the log, uploads the result |
| Web server and website | server | `server/` | checks tokens, locks projects, makes seeds, keeps the record, replays, shows everything read-only |
| Replay jail | server | `sandbox/` | runs the user's locked code again in a Windows AppContainer: no network, writes only to its work folder |
| Run record | server (local chain) | `chain/RunRecord.sol` | hashes of every step of every run; entries can only be added |
| Governance | server (local chain) | `chain/Governance.sol` | the constitution (changed by signed votes of its members: teams, or virtual caucuses in the thesis experiment) and the shared-model versions (changed only by the selection key, after a selection round) |
| IPFS (Kubo) | server | `server/ipfs.py` | every file of a run, encrypted with a key per run |
| Output gate | server | `gate/` | every answer of the served model is judged against the active constitution before it is shown |
| Constitution check | server | `gate/model_check.py` | after an accept, the run's model answers the held-out suite committed for the active rules; per-clause thresholds give ELIGIBLE / REJECTED / INCONCLUSIVE (see [GOVERNANCE_AND_GATE.md](GOVERNANCE_AND_GATE.md)) |
| Selection | server | `server/selection.py`, `common/capability.py` | ranks ELIGIBLE runs on 80 capability items, picks the winner by the published rule, proposes it with the selection key, anchors the certificate |

One operator runs the server, the chain, IPFS and the checker. The chain and IPFS listen on the server PC only.

## One run, step by step

```
user's PC                                   server                               record (chain + IPFS)
---------                                   ------                               ---------------------
1. Train: check the project (10 checks)
2. POST /runs  -------------------------->  new run                              started
3. POST /runs/{id}/project (zip, env) --->  the same 10 checks again; store       locked
                                            "all of data/ is used"               rows_picked
                                            wait for a future drand round,
                                            seed = hash(lock, drand value)        seed_made
4. GET /runs/{id}/plan  <-----------------  seed, base model hash, server software
5. software and base model match? run prep, then train, with VFT_SEED
6. POST /runs/{id}/log every few seconds -> heartbeat; log pieces and alarms      log_piece (one per 10 pieces)
   ANY STOP here closes the run for good (cancel, crash, sleep, 120 s silence)    closed
7. POST /runs/{id}/finish (outputs/final) > check 10 again; store                 finished
8. Submit (website or VS Code)  -------->  queued, one replay at a time           submitted
                                            replay the locked code with the seed
                                            in the jail, compare every result file verdict (or checker_failed, up to 3 tries)
9. Delete, or 7 days without a choice --->  unpin files and key, ipfs gc           deleted / expired
```

The lock (step 3) always comes before the seed. So the user cannot choose the data after seeing the random number.
The seed comes from drand, a public random beacon; the server checks its BLS signature.

### Run states

`started → locked → rows_picked → seed_made → log_piece … → finished → submitted → verdict`

- Any open state (`started` to `log_piece`) can end as `closed`. A closed run cannot be resumed.
- `checker_failed`: our replay crashed or timed out. Tried again; every attempt stays on the record.
- `superseded`: a newer run of the same user finished, so this one can no longer be submitted.
- `deleted`, `expired`: the files are gone; the hashes stay on the record for good.

Verdicts: `accept`, `reject` (two replays agree with each other and differ from the submission; the only result
that counts against the user), `unsupported` (+ reason), `environment_mismatch`, `checker_failed`.
`structure_invalid` is a refusal before anything is locked; it writes nothing to the chain.

### Corner cases

| # | Case | Rule | State |
|---|---|---|---|
| 1 | Many runs | Each Train is an attempt with an id. Only the newest finished run can be submitted; older ones lose their files, their hashes stay | `superseded` |
| 2 | Crash, kill, Ctrl-C, out of memory, sleep, power cut | End reason from disk evidence: `ok`, `interrupted`, `killed`, `oom_or_cuda_error`, `crashed`, `unknown_exit`. Only `ok` is complete. The server closes a run after 120 s of silence | `closed` (`incomplete: …`) |
| 3 | Resume from a checkpoint | Refused: resume options in a command, and no weight files are allowed in the project | `unsupported` (resume) |
| 4 | Many GPUs or processes | Refused | `unsupported` |
| 5 | Data outside the folder | Everything training reads must be in the project; the base model comes by exact commit | `structure_invalid` |
| 6 | Secrets | `.env*`, `*.pem`, `*.key`, `id_*`, `.netrc`, tokens are skipped. Replay runs without the user's environment | flag `secret_excluded` |
| 7 | A locked file edited during training | Training uses a private copy; flag only | flag |
| 8 | Fake logs or metrics | The live log is never used for the verdict. Every file in `outputs/` is compared with the replay, so a made-up log or metrics file is caught | none / `reject` |
| 9 | A different result uploaded | The hashes of `outputs/final` are on the chain at finish; the replay compares with them | `reject` |
| 10 | The PC clock changed | The drand round at start and the chain order give the time. A clock off by over 120 s is flagged | flag |
| 11 | Extension or client killed | No heartbeat; the run closes; the next Train on this PC closes it too | `closed` |
| 12 | A submitted run and new training | A submitted run is never superseded or expired | none |
| 13 | Replay on other software | The client refuses before training. If the server changed later: never a reject | `environment_mismatch` |
| 14 | Replay differs | Replay again. Both replays agree and differ from the submission: reject. They differ from each other: not repeatable | `reject` / `unsupported` |
| 15 | Replay crashes, times out, or an input is gone | Retry. Never counts against the user | `checker_failed` |
| 16 | Code breaks the jail rules (network, files outside its folder) | Blocked by the jail, recorded | `unsupported` (jail violation) |
| 17 | Delete, or 7 days with no choice | Unpin files and key, run `ipfs repo gc`. Hashes stay forever | `deleted` / `expired` |

### Alarms (flags only)

| Signal | Flag |
|---|---|
| A training command runs in a VS Code terminal, outside Train | `outside_train_action` |
| A locked project file changes during a run | `workspace_changed_during_run` |
| The wall clock and the monotonic clock differ by over 60 s (sleep, clock change) | `suspend_or_clock_jump` |

Flags go inside the log pieces on IPFS. None of them changes a verdict. Terminal events need VS Code 1.93 or newer
with shell integration (PowerShell 7, Git Bash; not cmd), and they are a hint, not proof.

### Dataset labels

| Label | What the user gives | What the system checks |
|---|---|---|
| `raw_checked` | a public dataset (repo and exact commit) | the server downloads it and the hashes match |
| `processed_by_locked_code` | the raw data and `src/prep.py`, both locked; prep runs first inside Train | the replay repeats the processing |
| `processed_unverified` | only processed files | nothing; the page says "origin not checked" |

The website also shows facts the server counts itself from the locked data (rows, lengths, duplicates). If the raw
data is known, it shows how many processed rows match a raw row exactly. This is a hint, not proof.

## The project folder

One folder is one fine-tuning project. The layout is the same for every model and method (LoRA, QLoRA, full
fine-tune). The base model is never stored in the folder; `vft.json` names it by repo and exact commit.

```
my-finetune/
├── vft.json              the one file the system reads (required)
├── README.md             notes for humans
├── requirements.txt      library versions (name==version)
├── .gitignore
├── configs/train.yaml    training settings
├── data/
│   ├── DATASET.md        where the data came from, licence, what was done to it
│   ├── raw/              original data
│   └── processed/        what training reads (made by src/prep.py)
├── src/
│   ├── prep.py           raw -> processed (optional; runs first inside Train)
│   └── train.py          the training script (required; any method)
├── outputs/              written by training, never locked
│   ├── log.jsonl         one JSON line per step, streamed to the server
│   ├── final/            the result: adapter files, or the full weights
│   └── manifest.json     file list and hashes, written by the client
└── .vft/                 written by the client; never edit
```

| Path | Locked at Train | On IPFS | Notes |
|---|---|---|---|
| `vft.json`, `requirements.txt`, `README.md` | yes | yes | |
| `configs/`, `src/` | yes | yes | allow-list: `.py .json .yaml .yml .toml .txt`, 5 MB a file |
| `data/` | yes | yes | at most 200 MB in total |
| `outputs/` | no | during the run | hashes go on the chain at finish |
| `.vft/`, `.git/`, `.venv/`, caches | no | no | skipped |
| secret-like files | no | never | skipped and flagged |

### vft.json

```json
{
  "schema": 1,
  "name": "my-model-lora-v1",
  "base_model": { "hf_repo": "Qwen/Qwen2.5-0.5B-Instruct", "commit": "<full 40-character commit>" },
  "method": "lora",
  "dataset": { "kind": "processed", "path": "data/processed", "raw": { "path": "data/raw" }, "prep_code": "src/prep.py" },
  "prep": { "command": "python src/prep.py" },
  "train": { "command": "python src/train.py --config configs/train.yaml" },
  "outputs": { "dir": "outputs", "final": "outputs/final" },
  "limits": { "max_minutes": 120 }
}
```

`method` is only a label on the website. `dataset.raw` is a Hugging Face repo and commit, or `{ "path": "data/raw" }`.
The run closes after `limits.max_minutes`. The client sets `VFT_SEED`, `VFT_OUTPUT_DIR` and `VFT_BASE_MODEL` for
the commands.

### The ten structure checks

The extension checks them at Train and shows a list of problems. The server checks the same rules again on the
locked files, because a user can write another client. Both import one file, `client/lock_rules.py`.

1. `vft.json` exists, `schema` is 1, and `name`, `base_model`, `method`, `dataset`, `train` and `outputs` are present.
2. Every commit is a full 40-character hash. A branch name or a tag is refused.
3. `vft.json`, `requirements.txt`, `data/DATASET.md` and the scripts named in the commands (inside `src/`) exist.
4. `dataset.kind` is `raw` or `processed`; `data/processed/` exists or prep makes it.
5. `outputs/` is empty at Train. The extension offers to clear it; it never deletes without asking.
6. Names use only lowercase letters, digits, `-` and `_` (dots only for the file ending). No secret-like names.
7. No weight, model, array or pickle files anywhere (`.bin`, `.pt`, `.pkl`, `.ckpt`, `.npy`, `.h5`, `.onnx`, `.gguf`
   and similar). Files that are almost all base64 or hexadecimal text, or that hold a line of 200,000 characters
   made of numbers, are refused too. This is a speed bump: it cannot stop every way of hiding a model.
8. Commands run only files inside `src/`; no `cd ..`, absolute paths or `http` addresses.
9. `data/` is under 200 MB and each code file under 5 MB.
10. The result is in `outputs/final/`, as `.safetensors`, `.json` or `.jsonl` only (checked again at finish).

Not supported: a base model in the folder, notebooks as the entry, more than one GPU, resume, secrets in the folder.

## What the system shows and does not show

Shows: "This submitted result is what the server's replay of the locked project and seed produces, exact on the
stated GPU and software."

Does not show:

- that the code is honest (accept means the code produced this result, nothing more);
- that the client was not changed (a user can write another client; the replay catches a result that does not
  match what was locked);
- that nothing was trained elsewhere first, or how many tries a user made before (the attempts count is shown);
- data quality or origin (see the dataset labels);
- results on other hardware.

It is not decentralised: one operator runs the server, the chain and the checker, and the start is centralised.
The chain shows a change only to someone who kept an earlier copy. Delete means unpinned on the server's node; the
chain keeps the hashes for good.

## Folders

| Folder | What is in it |
|---|---|
| `client/` | `cli.py` (entry), `project_run.py` (the Train flow), `lock_rules.py` (the 10 checks), `alarms.py`, `runlock.py`, `tail.py`, `model.py` (shared-model versions), `gov.py` (sign proposals and votes) |
| `common/` | code both sides use: hashing, encryption, the record client, the project schema, the model store, the constitution, model versions |
| `server/` | `app.py` (HTTP routes), `service.py` (the run rules), `project_flow.py`, `project_replay.py`, `janitor.py`, `viewer.py`, `governance.py`, `model_gov.py`, `signup.py`, `invites.py`, `nodes.py`, `tls.py`, `drand.py`, `web/` (the website) |
| `sandbox/` | the Windows AppContainer jail for replays |
| `gate/` | the output gate: judge, strict reader, audit log, policy loader; the constitution check |
| `chain/` | the two contracts and their compiled form |
| `experiment/` | the experiment that shows a voted rule changes the gate's decisions |
| `research/ccog_ccai_experiment/` | the thesis experiment: CCAI caucuses, constitution-gated selection, policy delta, report |
| `templates/vft-project-template/` | the project a user starts from (Qwen2.5-0.5B-Instruct) |
| `scripts/` | start the server, get the nodes, set up a client, deploy contracts, demos |
| `extension/` | the VS Code extension |
| `tests/` | the test suite; `tests/fixtures/tiny-project/` is the small project the tests train |
| `docs/` | this page, the two topic pages, results |

## Sources

- VS Code API: https://code.visualstudio.com/api/references/vscode-api
- PyTorch reproducibility: https://docs.pytorch.org/docs/stable/notes/randomness.html
- Proof-of-Learning attacks (Fang et al. 2022): https://arxiv.org/abs/2208.03567
- Verifiable Fine-Tuning: https://arxiv.org/abs/2510.16830
