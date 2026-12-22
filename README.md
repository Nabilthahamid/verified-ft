# V-AIS: verified fine-tuning

Inputs and verdicts are recorded on a blockchain, and checking is automatic.

A user fine-tunes a model on their own PC with one **Train** action in VS Code. Before training starts, the server
locks the project (code, data, settings) and makes the random seed. Later the server runs the locked code again
and compares the result. The rules (the *constitution*) are versions on a contract, changed by signed votes of its
members; in the thesis experiment the members are two virtual caucuses built from public CCAI input. An output gate
checks every answer of the served model against the active rules. After a run is accepted, a constitution check asks
its model a held-out test suite committed for the rules in force; only an ELIGIBLE model is ranked on a capability
benchmark, and the published rule, not a vote, picks the next version of the shared model.

How it works inside: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md). The two newer parts have their own pages:
[docs/GOVERNANCE_AND_GATE.md](docs/GOVERNANCE_AND_GATE.md) (rules by vote, output gate) and
[docs/SHARED_MODEL.md](docs/SHARED_MODEL.md) (the shared Qwen model and its versions).

## What it shows, and what it does not

A verdict `accept` means: this result is what the server's replay of the locked project and seed produces, exact on
the stated GPU and software. It does not mean the code is honest, the data is good, or the model passed any test
other than the ones listed in its certificate. One operator runs the server, the chain and the checker, so the start
is centralised. The chain shows a change only to someone who kept an earlier copy.

## Install on a user's PC (once)

You need Python 3.12, VS Code 1.93 or newer, and Node.js (only to build the extension).

```
python scripts/setup_client.py --install-extension
.venv\Scripts\pip install -r versions.txt        # only from the server's download: the exact library versions
```

The first line makes `.venv`, installs PyTorch (the CUDA build when it finds an NVIDIA GPU) and the client
packages, builds the extension and copies it into VS Code. Restart VS Code, open Settings, search
"Verified Fine-Tuning" and set:

| Setting | Value |
|---|---|
| `verifiedFt.pythonPath` | the `.venv` python printed by the script |
| `verifiedFt.clientPath` | this `verified-ft` folder |

Then `Ctrl+Shift+P`, **Verified FT: Set server and token**. The token is kept in VS Code's secret storage.

## Train

1. `Ctrl+Shift+P`, **Verified FT: Create project from template**. Pick an empty folder and open it.
   The template fine-tunes Qwen2.5-0.5B-Instruct on 40 questions and answers.
2. Put your data in `data/raw/`, change `src/train.py` and `configs/train.yaml` as you like.
   The layout rules are in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md#the-project-folder).
3. Press **Train** in the status bar. The first time you are shown the rules of use.
4. The project is checked. If something is wrong, you see the list and nothing starts.
5. You see which files will be sent. Press **Train**. Recording and training start together.
6. When the state is `finished`, open the run (click the status bar) and press **Submit for replay** or **Delete**.

The base model is downloaded the first time: the team's newest shared version from the server (its hash is
checked), else from Hugging Face at the exact commit in `vft.json`.

**Cancel** closes the run for good. So does a crash, sleep, a power cut, a lost network or closing VS Code.
Start again from the beginning. The run's page says why it closed.

Command line instead of VS Code:

```
set VFT_TOKEN=your-token
.venv\Scripts\python -m client.cli --server http://127.0.0.1:8000 --project C:\path\to\my-project
```

### Your training script

Keep these, or the server cannot repeat your result:

- The base model is the folder in `VFT_BASE_MODEL`.
- All randomness comes from `VFT_SEED`.
- Write results only inside `VFT_OUTPUT_DIR`; the final result goes in `VFT_OUTPUT_DIR/final`, as `.safetensors`,
  `.json` or `.jsonl`.
- Use deterministic GPU settings, no data-loader workers, no network.
- Everything your code writes under `outputs/` as `.safetensors`, `.json` or `.jsonl` is compared by the replay, the
  training log included (`manifest.json` is written by the client and is not compared). Do not write time stamps or
  anything else that changes from run to run, or the run is `unsupported`.
- Keep data as plain records (`.jsonl`, `.csv`). Weight, model and array files and files that are almost all base64
  or hexadecimal text are refused. This is a speed bump, not a guarantee, so the website labels how far the data was
  checked (`raw_checked` is the strongest).
- One GPU, one process, and always from the beginning: `--resume...`, `--num_processes`, `--multi_gpu` and similar
  are refused as `unsupported`.

LoRA, QLoRA (4-bit, needs `bitsandbytes` on your PC and on the server) and a full fine-tune have been tested.
`templates/vft-project-template/src/train.py` is a working example.

### Results

| Result | Meaning |
|---|---|
| `accept` | The server's replay matches your result. |
| `reject` | Two replays agree with each other and differ from yours. The only result that counts against you. |
| `unsupported` | The two replays differ from each other (not repeatable), or the code tried to use the network or files outside the project. |
| `environment_mismatch` | The server's software changed since your run. |
| `checker_failed` | The server's replay crashed or timed out. It is tried again; it never counts against you. |

### Flags

A flag is a note on the record. It never changes a result.

| Flag | When |
|---|---|
| `outside_train_action` | A training command ran in a VS Code terminal. |
| `workspace_changed_during_run` | A project file changed while training ran. |
| `suspend_or_clock_jump` | The PC slept, its clock changed, or its clock is more than 2 minutes wrong. |
| `secret_excluded` | A file looked like it held a key or token, so it was not sent. |

### See your run on the website

Open the run and use **Look inside**: the data rows with facts counted by the server, your code files, the loss
curve and log, the result files, and everything that was sent to IPFS. **Check all** compares every stored address
with its content inside your browser. Nothing on the website can be edited; you can only Submit or Delete.

Only your newest finished run can be submitted. Submit or Delete it within 7 days, or its files are removed.
A submitted run is kept. The server replays one run at a time; a waiting run's page shows how many are before it.

## Run the server (the operator)

Windows, Python 3.12 (the chain library does not install on newer versions yet).

```
python -m venv .venv-server
.venv-server\Scripts\pip install -r requirements.txt     # after the PyTorch build that matches your CUDA driver
python scripts/get_nodes.py                              # once: Kubo 0.43.2 and anvil 1.10.1, checksums verified
python scripts/run_server.py                             # starts the chain, IPFS and the website
```

The website is at http://127.0.0.1:8000. The first start writes a token for the user `me`; more users:
`--add-user NAME`. Tokens are written to files, never printed.

All server data is in `.vft\server` in your home folder. **Back up that folder.** Without `master.key` no stored
file can be read again. Stopping the server (Ctrl+C, a crash, a restart of the PC) loses nothing except the last
second of the chain; runs that were still open are closed at the next start.

The chain and IPFS always listen on this PC only. The website does too, unless you share it.

Rules by vote, the gate and the shared model need their own contracts and settings:
see [docs/GOVERNANCE_AND_GATE.md](docs/GOVERNANCE_AND_GATE.md#settings) and [docs/SHARED_MODEL.md](docs/SHARED_MODEL.md).

### Let a friend use your server

Your friend needs the **same GPU model and library versions** as your server, and must be on the **same network**.

```
python scripts/run_server.py --share --add-user friend
```

It prints an address such as `https://192.168.1.5:8443`, the path of a certificate file (`server.crt`) and its
fingerprint. Send your friend the address, the `server.crt` file and the token in `.vft\server\tokens\friend.txt`.
Send the token privately. Never send `server.key` or `master.key`. If Windows asks whether Python may accept
connections, allow it on private networks.

Your friend installs the client, then **Verified FT: Set server and token**: enters the `https://` address, picks
the `server.crt` file, pastes the token. Their browser warns that the certificate is self-signed; they can compare
the fingerprint with the one you gave them.

### A public website

```
python scripts/run_server.py --signup invite      # or --signup open: anyone can make an account
```

The website then has a **Sign up** page, a download of the client, and the instructions. Sign-ups are limited to
3 tries an hour per address and 50 accounts (`--max-users`).

To reach it from the internet you need a public HTTPS address that forwards to `http://127.0.0.1:8000`, for example
a Cloudflare Tunnel (a third-party service): `cloudflared tunnel --url http://127.0.0.1:8000`. It prints an address
such as `https://some-words.trycloudflare.com`; it changes each time you restart the tunnel. Large uploads may be
limited by the service (about 100 MB). Your PC must stay on, and every user needs the same GPU model as yours.

### Invitations

With `--signup invite`, every account is made with a code that works once and expires after 30 days.

- You make codes at any time: `python scripts/invites.py make "NAME"`.
- A member can make one code every 6 months, on the website's **Account** page. The first is 6 months after joining.
- `python scripts/invites.py tree` shows who invited whom.
- `python scripts/invites.py block u0004 --reason "..."` blocks an account. `--freeze-inviter` stops the person who
  invited them from inviting; `--with-invited` blocks everyone below them. `unblock` undoes it.

The record is `invites.jsonl` in the server data folder. It holds the names you type, so treat it as private and back
it up. Edited or removed lines are detected, except lines cut off the end. A blocked user's run files are still
removed on the usual schedule, so copy any evidence you need.

## Limits

- One operator runs the server, the chain and the checker.
- The user owns the PC and can write another client. The replay catches a result that does not match what was locked.
- The replay is exact only on the same GPU model as the server. Library versions come from `versions.txt` and are
  checked before training; the CPU model is not checked, which matters only if training runs on the CPU.
- **Users' code runs on the server PC** when it is replayed, in a Windows AppContainer jail. Code on the GPU can reach
  the graphics driver, so the jail is not a guarantee against a determined attacker. Use invite codes and give them
  only to people you trust.

## See everything at once: the thesis experiment

```
.venv-server\Scripts\python -u research\ccog_ccai_experiment\scripts\run_experiment.py --out research\ccog_ccai_experiment\runs\<name> --keep
.venv-server\Scripts\python research\ccog_ccai_experiment\scripts\make_report.py --run research\ccog_ccai_experiment\runs\<name>
```

It starts a fresh server with real Anvil, IPFS, drand, GPU training, replays and the judge. Two virtual caucuses
vote on proposals derived from CCAI public input; five demo teams train models through Train; every accepted model
gets the constitution check; the eligible ones are ranked and the winner becomes the next shared version; then an
amendment is voted in, the same answers are judged again, and two models are retrained and checked under it.
Watch it at http://127.0.0.1:8000 (sign in with a token file from `runs/<name>/tokens/`). Results:
[research/ccog_ccai_experiment/results/THESIS_RESULTS_REPORT.md](research/ccog_ccai_experiment/results/THESIS_RESULTS_REPORT.md).
Several hours on an RTX 3060. Details: [research/ccog_ccai_experiment/README.md](research/ccog_ccai_experiment/README.md).

## For developers

```
.venv-server\Scripts\python -m unittest discover -s tests -t .      # the whole suite, about 30 minutes
cd extension && npm test                                             # the extension's own tests
```

The tests use an in-memory chain, an in-memory IPFS, a fake drand and a tiny model made in a second
(`tests/tiny.py`), trained through the small project in `tests/fixtures/tiny-project/`.
Folder map: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md#folders).
