# Verified fine-tuning: user guide

Inputs and verdicts are recorded on a blockchain, and checking is automatic. You press **Train** once; later the server runs your locked code again and compares the result.

## Install on a user's PC (once)

You need Python 3.11 or newer, VS Code 1.93 or newer, and Node.js (only to build the extension).

```
python scripts/setup_client.py --install-extension
```

It makes `.venv`, installs PyTorch (the CUDA build when it finds an NVIDIA GPU), installs the client packages, builds the extension and copies it into VS Code. Restart VS Code, open Settings, search "Verified Fine-Tuning" and set:

| Setting | Value |
|---|---|
| `verifiedFt.pythonPath` | the `.venv` python printed by the script |
| `verifiedFt.clientPath` | this `verified-ft` folder |

Then `Ctrl+Shift+P`, **Verified FT: Set server and token**. The token is kept in VS Code's secret storage.

## Train

1. `Ctrl+Shift+P`, **Verified FT: Create project from template**. Pick an empty folder and open it.
2. Put your data in `data/raw/`, set the base model in `vft.json`, change `src/train.py` and `configs/train.yaml` as you like. The layout rules are in `STRUCTURE.md`.
3. Press **Train** in the status bar. The first time you are shown the rules of use.
4. The project is checked. If something is wrong, you see the list and nothing starts.
5. You see which files will be sent. Press **Train**. Recording and training start together.
6. When the state is `finished`, open the run (click the status bar) and press **Submit for replay** or **Delete**.

**Cancel** closes the run for good. So does a crash, sleep, a power cut, a lost network or closing VS Code. Start again from the beginning. The run's page says why it closed (`incomplete: ...`).

The base model in the template (`local/signs-tiny`) is a small test model. To use it, add it to your model store once:

```
.venv\Scripts\python -m common.model_store add local/signs-tiny 0000000000000000000000000000000000000001 models\signs-tiny
```

Command line instead of VS Code:

```
set VFT_TOKEN=your-token
.venv\Scripts\python -m client.cli --server http://127.0.0.1:8000 --project C:\path\to\my-project
```

## See your run on the website

Open the run and use **Look inside**: the data rows with facts counted by the server, your code files, the loss curve and log, the result files, and everything that was sent to IPFS. **Check all** compares every stored address with its content inside your browser. Nothing on the website can be edited; you can only Submit or Delete.

Only your newest finished run can be submitted. Submit or Delete it within 7 days, or its files are removed. A submitted run is kept.

## Your training script

Keep these, or the server cannot repeat your result:

- The base model is the folder in `VFT_BASE_MODEL`.
- All randomness comes from `VFT_SEED`.
- Write results only inside `VFT_OUTPUT_DIR`; the final result goes in `VFT_OUTPUT_DIR/final`, as `.safetensors`, `.json` or `.jsonl`.
- Use deterministic GPU settings, no data-loader workers, no network.
- Everything your code writes under `outputs/` as `.safetensors`, `.json` or `.jsonl` is compared by the replay, the training log included (`manifest.json` is written by the client and is not compared). Do not write time stamps or anything else that changes from run to run, or the run is `unsupported`.
- Keep data as plain records (`.jsonl`, `.csv`). Weight, model and array files (`.npy`, `.onnx`, `.h5`, `.gguf` and similar) and files that are almost all base64 or hexadecimal text are refused. This is a speed bump, not a guarantee: a model can be hidden in other ways, so the website labels how far the data was checked (`raw_checked` is the strongest).
- One GPU, one process, and always from the beginning: a train command with `--resume...`, `--num_processes`, `--multi_gpu` or similar is refused as `unsupported`.

LoRA, QLoRA (4-bit, needs `bitsandbytes` on your PC and on the server) and a full fine-tune have been tested.

`templates/vft-project-template/src/train.py` is a working example.

## Results

| Result | Meaning |
|---|---|
| `accept` | The server's replay matches your result. |
| `reject` | Two replays agree with each other and differ from yours. The only result that counts against you. |
| `unsupported` | The two replays differ from each other (not repeatable), or the code tried to use the network or files outside the project. |
| `environment_mismatch` | The server's software changed since your run. |
| `checker_failed` | The server's replay crashed or timed out. |

## Flags

A flag is a note on the record. It never changes a result.

| Flag | When |
|---|---|
| `outside_train_action` | A training command ran in a VS Code terminal. |
| `workspace_changed_during_run` | A project file changed while training ran. |
| `suspend_or_clock_jump` | The PC slept, its clock changed, or its clock is more than 2 minutes wrong. |
| `secret_excluded` | A file looked like it held a key or token, so it was not sent. |

## Run the server (the operator)

Windows, Python 3.12 (the chain library does not install on newer versions yet).

```
python scripts/get_nodes.py                                   # once: Kubo 0.43.2 and anvil 1.10.1, checksums verified
python -m common.model_store add local/signs-tiny 0000000000000000000000000000000000000001 models\signs-tiny
python scripts/run_server.py --model models\signs-tiny        # starts the chain, IPFS and the website
```

The website is at http://127.0.0.1:8000. The first start writes a token for the user `me`; more users: `--add-user NAME`. Tokens are written to files, never printed.

All server data is in `.vft\server` in your home folder. **Back up that folder.** Without `master.key` no stored file can be read again. Stopping the server (Ctrl+C, a crash, a restart of the PC) loses nothing except the last second of the chain; runs that were still open are closed at the next start.

The chain and IPFS always listen on this PC only. The website does too, unless you share it.

## Let a friend use your server

Your friend needs the **same GPU model and library versions** as your server, and must be on the **same network** (for example the same Wi-Fi).

**You (the operator):**

```
python scripts/run_server.py --model models\signs-tiny --share --add-user friend
```

It prints an address such as `https://192.168.1.5:8443`, the path of a certificate file (`server.crt`) and its fingerprint. Send your friend the address, the `server.crt` file and the token in `.vft\server\tokens\friend.txt`. Send the token privately. Never send `server.key` or `master.key`.

If Windows asks whether Python may accept connections, allow it on private networks. This may need an administrator's password.

**Your friend:** installs the client (see the first section), then `Ctrl+Shift+P`, **Verified FT: Set server and token**: enters the `https://` address, picks the `server.crt` file, pastes the token. The base model must be in their model store too.

On the website their browser warns that the certificate is self-signed. They can compare the fingerprint it shows with the one you were given, then continue.

Your friend's code runs on your PC when it is replayed. Share only with people you trust.

## A public website

Start the server with sign-up turned on:

```
python scripts/run_server.py --model models\signs-tiny --signup invite
```

The website then has a **Sign up** page, a download of the client, and the instructions. With `invite`, a new user needs a one-use code (see Invitations below). With `--signup open` anyone can make an account. Sign-ups are limited to 3 tries an hour per address and 50 accounts (`--max-users`).

**To reach it from the internet** you need a public HTTPS address that forwards to `http://127.0.0.1:8000`. One way, without changing your router, is a Cloudflare Tunnel (a third-party service): install `cloudflared`, then run

```
cloudflared tunnel --url http://127.0.0.1:8000
```

It prints an address such as `https://some-words.trycloudflare.com`. That is the address for your users, in the browser and in VS Code; no certificate file is needed. The address changes each time you restart the tunnel. Large uploads may be limited by the service (about 100 MB).

Your PC must stay on, and every user needs the same GPU model as yours.

**Risk:** a user's code runs on your PC when it is replayed. The sandbox is not a guarantee against a determined attacker. Use invite codes, and only give them to people you trust.

## Invitations

With `--signup invite`, every account is made with a code that works once and expires after 30 days.

- You make codes at any time: `python scripts/invites.py make "Rahim"`.
- A member can make one code every 6 months, on the website's **Account** page. The first is 6 months after joining.
- `python scripts/invites.py tree` shows who invited whom.
- `python scripts/invites.py block u0004 --reason "..."` blocks an account. Add `--freeze-inviter` to stop the person who invited them from inviting, or `--with-invited` to block everyone below them. `unblock` undoes it.

The record is `invites.jsonl` in the server data folder. It holds the names you type, so treat it as private and back it up. Edited or removed lines are detected, except lines cut off the end. A blocked user's run files are still removed on the usual schedule, so copy any evidence you need. An old `invite.txt` no longer works.

## The replay queue

The server replays one run at a time. A waiting run's page shows how many are before it.

## Limits

- One operator runs the server, the chain and the checker. A change to the record shows only to someone who kept an earlier copy.
- The user owns the PC. Nothing stops them from writing another client. The replay catches a result that does not match what was locked.
- The main limit is the GPU: the replay is exact only on the same GPU model as the server. The library versions are installed from `versions.txt` and checked before training; the CPU model is not checked, which matters only if training runs on the CPU.
- Code that runs on the GPU can reach the graphics driver, so the server's jail is not a guarantee against a determined attacker. Run the server only for people you trust for now.
- An older flow with a built-in trainer and a filter menu still works from the command line (`client.cli --dataset ... --filter-file ...`).
