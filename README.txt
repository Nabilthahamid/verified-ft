verified-ft: code for the build guide "Build guide: verified fine-tuning recorder (option A)"

There is no database. The record lives in a smart contract (chain/RunRecord.sol) and every file lives on IPFS.
Folder layout is the one in Step 1 of the guide. Run everything from this folder.

1. Set up (Linux, Python 3.11 or newer):
     python3 -m venv .venv && source .venv/bin/activate
     pip install torch transformers peft safetensors accelerate cryptography requests web3 eth-tester py-evm
   (install the PyTorch build that matches your CUDA driver first; see pytorch.org)

2. Run all tests (about 100 seconds on a CPU, tiny random model, in-memory test chain, no GPU needed):
     python -m unittest discover -s tests -t .

3. Sandbox probes (Linux x86-64, kernel 5.13 or newer):
     mkdir probe_work && python3 sandbox/probes.py probe_work

4. The contract is already compiled in chain/build/RunRecord.json. To rebuild it:
     npm install solc@0.8.26 && node chain/compile.js

Tested versions: torch 2.15.0 (CPU), transformers 5.26.0, peft 0.22.0, safetensors 0.8.0, tokenizers 0.23.3,
cryptography 51.0.1, requests 2.34.2, web3 8.0.0, eth-tester 0.14.0b1, py-evm 0.12.1b1, solc 0.8.26, Python 3.13, kernel 6.18.

NOT tested: a GPU run, a real model, live drand, IPFS, the contract on a real node such as anvil (only on the
in-memory test chain), a real server (you write server/app.py and server/ipfs.py), the Tkinter window
(client/window.py), WSL2. The sandbox and the contract have had no outside security review.


=== Added: the parts the guide said you write (server, worker, studies) ===
server/ipfs.py      Kubo client (add/get/unpin/gc) + MemoryIpfs for tests
server/service.py   all server logic: the order of one run, limits, idle timer, restart recovery, replay worker (process())
server/app.py       FastAPI routes (only the routes of Step 4, no edit route) + a small website page for /runs and /runs/{id}
server/admin.py     operator commands: master-key, deploy, add-user, verify RUN, retry RUN, gas
scripts/make_dataset.py  builds data/fixed_dataset.jsonl (+ labelled refusal rows, held-out and eval sets)
scripts/evaluate.py      Study B measures: refusal rate, held-out loss, QA accuracy
scripts/study_a.py       Study A on your GPU (honest repeats + every cheat, CSV + false-reject rate)
scripts/study_b.py       Study B: selections x 3 seeds, report vs the random-subset spread
tests/test_server.py     full run through the real client and HTTP server, second Start refused, cheats, timer, restart, delete

Running it for real (Linux + NVIDIA GPU):
  pip install -r requirements.txt            # after the matching PyTorch build
  export VFT_MASTER_KEY=$(python -m server.admin master-key)      # keep a backup of this value
  ipfs init && ipfs daemon &                  # Kubo, port 5001
  anvil --state chain_state.json &            # or another node, port 8545
  export VFT_CONTRACT=$(python -m server.admin deploy)
  export VFT_MODEL_DIR=models/qwen-0.5b VFT_DEVICE=cuda
  python scripts/make_dataset.py              # data/fixed_dataset.jsonl
  TOKEN=$(python -m server.admin add-user)    # one per user
  python -m server.app                        # http://127.0.0.1:8000
  python -m client.cli --server http://127.0.0.1:8000 --token $TOKEN --dataset data/fixed_dataset.jsonl \
        --code-dir my_project --filter-file user_filter.py --model-dir models/qwen-0.5b
Submit on the website (/runs/<id>, paste the token once); the worker replays and writes the verdict.
Then: python scripts/study_a.py --model-dir models/qwen-0.5b ...   and   python scripts/study_b.py --model-dir models/qwen-0.5b

Tested here (Linux container, CPU, tiny model, in-memory chain/IPFS, fake drand): all 56 tests pass; sandbox probes give 5 accepted / 15 rejected.
Still NOT tested: GPU, real model, live drand, real IPFS (Kubo), anvil, the Tkinter window, scripts/study_a.py, study_b.py,
make_dataset.py, evaluate.py (written, never run: they need your model and GPU), the website page in a browser.
Notes: a run's server-side replay uses VFT_DEVICE, so train and replay on the same GPU model. The data-code sandbox needs Linux.
