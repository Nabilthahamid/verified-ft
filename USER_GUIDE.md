# Verified fine-tuning: user guide

Works on Windows and Linux. No Docker, no admin rights. Everything the user runs is Python plus a VS Code extension.

## The rules (what the software enforces)

1. **Everything is locked before training starts.** Dataset, the codebase (as a zip), the data filter, the settings, the trainer file hash, the base model hash and the PC's software (environment) are hashed and stored (encrypted) on the server. The hashes go on the record (a smart contract). Only after that does the server make the random seed, so the data cannot be chosen after seeing it.
2. **The user does not choose the training rows.** The data filter is a fixed menu (length, duplicates, language, labels, a fraction). No user code runs.
3. **Nothing can be paused, edited or resumed.** There is no pause and no resume. The program trains from a private read-only copy of the dataset, so editing the original file during training changes nothing.
4. **Any stop closes the run for good.** Cancel, closing VS Code, killing the program, a crash, a power cut, a lost network: the run is closed on the record (at once if the program can still say so, otherwise after 120 s of silence, and again at the next Start on the PC). The user starts again from the beginning. A closed run stays on the record and cannot be hidden: deleting only removes the files.
5. **Everything is traceable.** Every step (locked inputs, rows picked, seed, every log piece, every checkpoint, the result files, the verdict) is an entry with a hash. The trace view shows all of it.
6. **The server checks by training again.** After Submit the server replays the locked inputs with its own copy of the trainer and compares every checkpoint, the log and the manifest. A match is `accept`. Anything else is `reject` with the reason. A crash of the server's own checker is `checker_failed`, never a reject.

What a match proves: the submitted adapter was produced by the fixed trainer from the locked dataset, with the rows chosen by the filter menu and the locked settings. It does not prove the dataset is good or safe. Edits on the user's PC are detected, not prevented.

## Install on a user's PC (once)

You need Python 3.11 or newer (python.org), VS Code, and your fixed base model in a folder.

```
python scripts/setup_client.py --install-extension
```

It makes `.venv`, installs PyTorch (CUDA build when it finds an NVIDIA GPU, CPU otherwise), installs the client packages, checks them, copies the extension into VS Code, and prints two paths. Restart VS Code, open Settings, search "Verified Fine-Tuning" and paste:

| Setting | Value |
|---|---|
| `verifiedFt.pythonPath` | the `.venv` python printed by the script |
| `verifiedFt.clientPath` | this `verified-ft` folder |
| `verifiedFt.modelDir` | the base model folder |

Then `Ctrl+Shift+P`, **Verified FT: Set server and token** (the token is kept in VS Code's secret storage).

The same GPU model and the same package versions must be used for the server's replay and the user's training (training is exact to the bit only on the same hardware and software). The environment is recorded so a mismatch can be explained.

## Use

1. `Ctrl+Shift+P` -> **Verified FT: Start a verified run**.
2. Pick the dataset (`.jsonl`), choose filters from the menu (or none), and optionally settings such as `{"steps": 200, "lr": 0.0002}`. The open workspace folder is the codebase.
3. A dialog lists the exact files that will be sent and the files skipped (`.env`, keys, weights, files over 5 MB, links, `.git`). Press **Start**. From here nothing can be paused.
4. The status bar shows the state. When it says `finished`, open **My runs and trace** (click the status bar) and press **Submit for replay**. The verdict appears in the trace.
5. **Cancel** (the command palette) closes the run permanently. Start again from the beginning.

Command line instead of VS Code:

```
.venv\Scripts\python -m client.cli --server http://SERVER:8000 --token TOKEN --dataset data.jsonl --code-dir . ^
    --filter-file my_filter.json --model-dir models\base --settings "{\"steps\": 200}"
```

Preview a filter before the run: `python -m common.filters data.jsonl my_filter.json`.

A filter file looks like `{"filters": [{"type": "max_output_chars", "value": 500}, {"type": "drop_duplicates", "field": "instruction"}]}`; `python -m common.filters` lists every filter.

## Run the server (the operator)

```
python -m server.admin master-key        # keep a backup; losing it makes every run unreadable
python -m server.admin deploy            # prints the contract address (needs a chain node on port 8545)
python -m server.admin add-user          # one token per user
python -m server.app
```

The server needs two services: a chain node (the record) and an IPFS node (the files). The guide suggests Foundry's `anvil` and Kubo. Those are third-party programs; this repository does not replace them. With no node running, `scripts/demo_server.py` uses an in-memory chain and storage that disappear when it stops (for trying the software only).

## Limits, stated plainly

- One operator runs the server, the chain and the checker. This is **not** decentralized: the chain shows tampering only to someone who kept a copy of an earlier state.
- The user owns the PC. Nothing stops them from writing a different client or editing files. The replay and the record catch a run that does not match what was locked.
- Custom filter code (Linux only, in a sandbox) still exists for the server but the clients and the extension use the menu only.
- Not tested: the extension inside a running VS Code window, a real chain node and IPFS, drand signatures.
