# PLAN v3: verified fine-tuning (auto-record, any training code, fixed structure)

Reviewed 2026-12-10. For: Nabil (thesis V-AIS). This version replaces v1 and v2. It is written for you and for Claude Code in VS Code. Read it with `STRUCTURE.md` (folder layout and names) and use `vft-project-template.zip` as the starter folder.

Your choices so far: your PC is the test server; no Docker in the product; the user presses one **Train** action; users may fine-tune **in any way (option 1: any training code, replayed in a jail on your PC)**; every user must follow one project structure.

---

## 0. Where you are now (from your status)

Built and working: fixed LoRA trainer; client (`client/cli.py`) with run lock, secret skipping and private read-only copy; VS Code extension (thin UI: Start, Stop, side panel, status bar, trace view); fixed filter menu (`common/filters.py`); server with replay and verdicts; hash-chained `RunRecord` contract; encrypted files; read-only website. A real run on your RTX 3060 (Windows, Python 3.12) was accepted by the replay.

Not done: click-through of a full run in VS Code; full test suite re-run after the latest changes; real chain node and real IPFS node (the demo is in memory); drand signature check; Train action, structure check, replay jail, cleanup rules, file viewer, updated guide.

## 1. What changed from the first plans

| Topic | Before | v3 |
|---|---|---|
| Start | Start button, or detect training from terminal events | **One Train action.** The extension runs the commands itself, so nothing is guessed. Detection is only an alarm |
| Training code | Your fixed LoRA trainer | **Any training code** (LoRA, QLoRA, full fine-tune, other). The built-in LoRA trainer stays as one example recipe. The server replays the user's locked code in a **jail** on your PC. This is the hardest part (decision D7) |
| Row choice | Filter menu or sandboxed `select_rows()` | The menu is now optional. With any code the rows and seed can not be enforced. A code that ignores the seed is caught only by the replay |
| Project layout | Free | **One fixed structure** (`STRUCTURE.md`), checked in the extension and again on the server |
| Dataset | Files only | Three labels: `raw_checked`, `processed_by_locked_code`, `processed_unverified` |
| Platform | Linux, Landlock, seccomp | Native Windows. Linux check with WSL2, not Docker |
| File watcher | Close the run if locked files change | **Do not close.** Training uses a private copy. Write a flag |
| Latest run only | Replace at start | Recommended: replace when the new run finishes ok (D1) |

## 2. Rules of use (show on first run, and on the website Rules page)

1. **Follow the project structure** in `STRUCTURE.md`. The extension checks it before Train, and the server checks the locked files again. A project that breaks the structure is refused and can not be submitted.
2. Train only with the Train action. Training started in a terminal is not recorded and can not be submitted.
3. One run at a time on one PC.
4. Keep code and data inside the project folder. The base model and any outside data come from Hugging Face with a fixed version (commit).
5. No secrets in the folder (`.env`, keys, tokens). They are skipped. A run that needs them fails.
6. Your training code must read the seed from `VFT_SEED`, write only inside `outputs/`, and use no network except the pinned base-model download. The jail blocks the rest.
7. Any stop closes the run for good: cancel, crash, sleep, power cut, lost network, VS Code closed. Start again from the beginning. No resume.
8. Keep the PC awake and online during a run.
9. Do not edit project files during a run. Edits do not change the run (private copy), but they are flagged on the record.
10. Use the same software as the server (OS, PyTorch, CUDA, GPU, libraries). The client checks this before training and refuses if different. This is not a reject.
11. One GPU. No notebooks, no multi-GPU.
12. After a run finishes: Submit or Delete within 7 days, or it is deleted. Submitted runs are kept.
13. The operator can read your files, because the replay needs them. The user agrees on first run.

## 3. Structure check (so every user follows the layout)

Run in two places. The extension checks at Train and shows the list of problems. The server checks the same rules on the locked file list, because a user can write another client. Rule details are in `STRUCTURE.md` section 8.

| Check | Failure |
|---|---|
| `vft.json` exists, `schema` is 1, every required field is present, commits are full 40-character hashes | `structure_invalid` |
| Required files exist: `vft.json`, `requirements.txt`, `data/DATASET.md`, `src/train.py` (the file named in `train.command`) | `structure_invalid` |
| Names use only lowercase letters, digits, `-`, `_`; no spaces; no secret-like names | `structure_invalid` |
| Weights or pickle files (`.bin`, `.pt`, `.pkl`, `.ckpt`) anywhere; `.safetensors` outside `outputs/` | `structure_invalid` |
| `outputs/` is empty at Train (the extension offers to clear it) | Train refused |
| `dataset.kind` is `raw` or `processed`; `data/processed/` exists or `prep` makes it | `structure_invalid` |
| Total size is under the caps | `structure_invalid` |

`structure_invalid` is a refusal before training. It is not a reject, and it is not counted against the user. The server writes no `locked` entry for it.

## 4. Alarms (the extension watches, flags only)

| Signal | What it does |
|---|---|
| A terminal command that looks like training (`accelerate launch`, `torchrun`, a script that imports `torch` and `transformers`) runs outside Train | Warning in the panel + flag `outside_train_action` on the next record |
| Locked project files edited during a run | Flag `workspace_changed_during_run` |
| Sleep or clock jump (wall clock and monotonic clock differ by over 60 s) | Flag `suspend_or_clock_jump` |
| VS Code or the client closed during a run | Run closes (rule 7) |

Flags go inside the log pieces on IPFS (no extra chain entries). None of them changes a verdict alone. The replay decides. Use only stable VS Code APIs. Terminal command events need VS Code 1.93 or newer with shell integration (PowerShell 7, Git Bash; not cmd), and they are a hint, not proof.

## 5. Dataset labels

| Label | What the user gives | What the system checks |
|---|---|---|
| `raw_checked` | A public dataset (repo and exact commit) | The server downloads it and the hashes match |
| `processed_by_locked_code` | The raw data and `src/prep.py`, both locked. `prep.command` runs first inside Train | The replay repeats the processing |
| `processed_unverified` | Only processed files, or `dataset.kind` missing | Nothing. The page says "origin not checked" |

The site also shows facts the server computes itself from the locked data (row count, length range, duplicates, language, label counts). If the raw data is known, it shows how many processed rows match a raw row exactly. This is a hint, not proof.

## 6. Corner-case rules

| # | Case | Rule | State |
|---|---|---|---|
| 1 | Many runs | Each Train is an attempt with an id. A **candidate** ended ok, wrote `outputs/final` and ran at least MIN_STEPS (20 steps or 5 percent of planned, the bigger). Only the latest candidate can be submitted. Older runs: files unpinned, hashes stay on chain, the site shows the attempts count | `superseded` |
| 2 | Crash, kill, Ctrl-C, out of memory, sleep, power cut | End reason from disk evidence, first match: `ok`, `interrupted`, `killed`, `oom_or_cuda_error`, `crashed`, `unknown_exit`. Only `ok` is complete. Heartbeat 30 s; the server closes the run after 120 s of silence. A half-written last log line is dropped | `incomplete` |
| 3 | Resume from checkpoint | Not supported. Detect: resume option in the arguments, a checkpoint folder older than the attempt, or a step above 0 at the start | `unsupported` (resume) |
| 4 | Many GPUs or processes | Not supported | `unsupported` (multi-gpu) |
| 5 | Data outside the folder | Hash every file the run reads. Do not follow symlinks. Hugging Face inputs: record repo, exact commit and file hashes; the server downloads that version. Never upload the base model. Mutable URL or streaming without a commit: refuse. Upload cap about 200 MB; above it, hash only (Hugging Face source required) | `structure_invalid` or `unsupported` |
| 6 | Secrets | Skip `.env*`, `*.pem`, `*.key`, `id_*`, `.netrc`, tokens; scan text files for token patterns; no environment variables. Replay runs with an empty environment | flag `secret_excluded` |
| 7 | Locked file edited | Private copy trains; flag only. Verdict comes from replaying the locked copy | flag |
| 8 | Fake logs or metrics | Never used for the verdict. Shown as "user supplied, not checked" | none |
| 9 | Different adapter submitted | The hash of `outputs/final` is on the chain at the end of the run. A different file is refused before replay | `reject` (binding) |
| 10 | System clock changed | Run start stores the newest drand round (nobody knew it earlier); chain position gives order. Local clock off by over 120 s from the beacon: flag | flag |
| 11 | Extension or client killed | No heartbeat; run closes; the chain shows the gap | `incomplete` |
| 12 | Submitted run + new training | A submitted run is never superseded or expired | none |
| 13 | Replay on other software | The client refuses before training (rule 10). If the server environment changed later: never reject | `environment_mismatch` |
| 14 | Replay differs | Replay again. Both replays agree with each other and differ from the submission: reject. The two replays differ from each other: the code is not repeatable (it ignored the seed or uses random GPU kernels) | `reject` / `unsupported` (not repeatable) |
| 15 | Replay crashes, times out, or an input is gone | Retry. Never counts against the user | `checker_failed` |
| 16 | Code breaks the jail rules (network, writes outside `outputs/`, reads outside the copy) | Blocked by the jail, recorded in the log | `unsupported` (jail violation) |
| 17 | Delete, or 7 days with no choice | Unpin files and key, run `ipfs repo gc`, write `deleted` or `expired`. Hashes stay forever | `deleted` / `expired` |

Verdict and run states: `accept`, `reject`, `checker_failed`, `incomplete`, `structure_invalid`, `unsupported` (+ reason), `environment_mismatch`, `superseded`, `deleted`, `expired`. Only `reject` counts against the user.

## 7. Build order (about 6 weeks)

| Step | Work | Done when |
|---|---|---|
| S1 (day 1-2) | Run the full test suite natively on Windows. Write down pass, fail, missing (sign-data tests included). Check Linux with WSL2 if you still want it | One honest table of results |
| S2 (day 2-4) | Click through a full run in a real VS Code window: Start, Stop, panel, status bar, trace view. Fix what breaks | One full run via the UI is accepted |
| S3 (week 1) | **Jail test.** With a tiny training script, try the options on your Windows PC (a separate low-privilege Windows user, Job Object limits, WSL2 with a Linux jail). Goals: no network, writes only inside `outputs/`, reads only the project copy, time limit, GPU works. Try CPU first, then GPU. Stop after 1 week and decide | A written result: which jail works, or fall back (D7) |
| S4 (week 2) | Structure: `project_schema.py`, `lock_rules.py`, the template in `templates/`, the structure check in the extension and on the server, `structure_invalid` | One test per check in section 3 |
| S5 (week 2-3) | `vft.json` + **Train** action (keep a Cancel), run `prep` then `train`, set `VFT_SEED` and `VFT_OUTPUT_DIR`, alarms from section 4, rules of use screen, dataset labels | Train starts recording and training together; each alarm has a test |
| S6 (week 3) | Real nodes with data on disk: Kubo (pinned version, localhost only) and a chain node that survives restart. Test add, pin, unpin, gc; restart the server and check old runs still load | Restart test passes |
| S7 (week 3-4) | Cleanup: contract changes (supersede when the new run finishes ok, `expired`, `lastTouch`, owner = server-keyed pseudonym), 7-day janitor, attempts count | Tests for rules 1, 12, 17 |
| S8 (week 4) | Read-only viewer: dataset rows, code files, loss curve, logs, results, "sent to IPFS" view. Check every CID in the browser. A test that proves there is no edit route | No write route exists |
| S9 (week 4-5) | Security: TLS for any non-localhost use; verify the drand BLS signature; one replay at a time in a queue, with queue position on the site | Tests with a known good and a forged drand value |
| S10 (week 5) | One test per rule in section 6. Old cheat tests still pass. Real GPU run with a second client (another Windows user account, or a second PC with the same software). Test 3 different fine-tune methods through the same structure | All green |
| S11 (week 6) | Study on one fixed dataset. Updated guide. Thesis text | Tables and figures |

## 8. Decisions for you

- **D1 When is an old run replaced?** (a) When a new run starts: simple, but a quick test run deletes your good unsubmitted run. (b) When the new run finishes ok: safer. Recommended: (b). It needs a small contract change: a finished-but-unsubmitted run must not block a new start.
- **D2 Expiry time.** 7 days is my pick.
- **D3 The study.** With any code, "cheats by the user's data code" has no subject. Suggested A: "Which cheats against the locked inputs, the log, the checkpoints and the adapter does replay catch?" (your 13 cheats). B (how much choosing rows changes a model) needs the filter menu as a recipe. Keep B on LoRA with the menu, or drop it. Ask your supervisor.
- **D4 Docker in tests.** Your status says the earlier suite ran in Docker. If the thesis says "no Docker", write "the system does not need Docker", or run the Linux check in WSL2.
- **D5 How others reach your PC.** Same Wi-Fi or LAN, with TLS. No tunnel services (they are third-party).
- **D6 Chain for real tests.** Anvil keeps state only on clean exit unless you give it a state file. Check that, or use another local dev chain with a data folder.
- **D7 The jail.** If S3 finds no safe jail for GPU training on Windows, fall back to: (a) your built-in recipes only (LoRA plus others you write), and (b) custom code in "recorded only" mode (`recorded_not_verified`, no replay). Decide at the end of S3, not later.

## 9. Risks, most important first

1. **The jail.** Windows has no Landlock or seccomp, and code on the GPU can reach the NVIDIA driver. Running strangers' code on your own PC is the biggest risk. Use a separate low-privilege user at least, and do not run the server on a PC with private files until S3 is done.
2. **Memory only.** Chain and IPFS are in memory, so a server restart loses every run. S6 comes before any test with other people.
3. **Same software only.** The replay matches only on the same GPU model, OS, PyTorch and CUDA. So the system can verify only users with the same profile (for now: Windows, RTX 3060, your PyTorch build). Write this profile in the thesis.
4. **Repeatability.** Arbitrary code often is not repeatable. Expect `unsupported` (not repeatable) for some honest users. Publish a short guide for the training script (seed, deterministic settings, one worker).
5. **Plain HTTP.** Dataset and token are visible on a network. TLS before anyone else connects.
6. **drand not verified.** Without the signature check, the random number is only a claim.
7. **One GPU.** A replay takes about as long as the training, and uses your GPU while you work. Queue it.
8. **Operator reads files.** Needs the consent screen (rule 13) and the delete rule.
9. **Untested.** Full UI run, sign-data tests, native tests after the last changes, real nodes, drand signatures, the jail.
10. **Token.** Do not paste tokens into chats.

## 10. What the system proves and does not prove

Proves: "This submitted adapter is what the system's replay of the locked dataset, code, settings and seed produces on the recorded software."

Does not prove: that the code is honest (accept means the code produced this adapter, nothing more); that the client was not changed (a user can write another client; replay catches a run that does not match what was locked); that nothing was trained elsewhere first (not detectable, and it does not break the narrow claim above); run shopping (so the attempts count is shown); dataset quality or origin (see the dataset labels); results on other hardware. It is not decentralized: one operator runs the server, the chain and the checker. The chain shows tampering only to someone who kept an earlier copy. Delete means unpinned on your node; the chain keeps hashes for good; other IPFS nodes may keep an encrypted copy. Wording: "Inputs and verdicts are recorded on a blockchain, and checking is automatic."

## 11. Sources (read in the research)

- VS Code API: https://code.visualstudio.com/api/references/vscode-api
- PyTorch reproducibility: https://docs.pytorch.org/docs/stable/notes/randomness.md
- Proof-of-Learning attacks (Fang et al. 2022): https://arxiv.org/abs/2208.03567
- Verifiable Fine-Tuning: https://arxiv.org/abs/2510.16830
