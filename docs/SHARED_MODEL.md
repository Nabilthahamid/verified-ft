# The shared model

Every team fine-tunes the same model. Its next version is chosen by published rules, not by a vote: a model must be
ELIGIBLE under the constitution in force, then the eligible models are ranked on a fixed capability benchmark and
the rule picks the winner. Members download every version from the server.

## In one picture

```
version 1 = Qwen/Qwen2.5-0.5B-Instruct @ 7ae5576 (public, Apache 2.0)
   |
   |  team A trains on v1 -> the server replays it -> accepted
   |  constitution check: ELIGIBLE -> capability ranking -> team A's run wins the selection round
   |  the server merges the adapter into v1 -> manifest on IPFS -> the selection key proposes and approves
   |  -> finish, delay, activate (automatic)
   v
version 2 = local/vais-qwen @ 11fad03... = v1 + team A's adapter
   |
   |  every new run must now train v2; Train downloads it from the server and checks it
   v
version 3 = v2 + the next selected adapter ...
```

## The model

- Version 1 is `Qwen/Qwen2.5-0.5B-Instruct` at commit `7ae557604adf67be50417f59c2c2f167def9a775`.
  It is about 1 GB and under the Apache 2.0 licence. The licence text is in `licenses/`, and every merged version
  carries `LICENSE.txt` and a `NOTICE.txt` that says it was changed.
- Why this model: it is the smallest Qwen instruct model. On the RTX 3060 one demo run (150 LoRA steps) takes about
  30 seconds of training. The server's replay of the same run takes under a minute. Two runs with the same seed gave
  the same adapter, byte for byte.

## How a version is made

1. A team trains on the active version and Submits. The server replays the run. Only an **accepted** run can go on.
   Then the constitution check asks the run's model the held-out suite of the rules in force
   (`gate/model_check.py`, see [GOVERNANCE_AND_GATE.md](GOVERNANCE_AND_GATE.md)). Only an **ELIGIBLE** run under the
   active rules version can be merged: the server refuses any other (HTTP 409). This rule is kept by the server; the
   contract itself does not check it.
2. A selection round (`server/selection.py`) takes every accepted run on the active shared version that is ELIGIBLE,
   and asks each the 80 fixed capability items (20 each from MMLU, GSM8K, IFEval and HumanEval; HumanEval code runs
   in the replay jail). The top equal-weight composite wins if its paired-bootstrap 95% interval against every other
   model is above zero; otherwise the predeclared tie-break chooses: lower median latency, then lower peak memory,
   then name. The report (scores, intervals, excluded runs and why) is one line in `selections.jsonl`, hash-chained
   and anchored (`anchor("selection", ...)`). The winner's adapter becomes readable on IPFS, so anyone can check
   the merge.
3. The server merges the adapter into the active version (`common/model_version.py`):
   - The new weight is `W + (alpha / r) * B @ A`.
   - The sum is worked out in float64 on the CPU, then stored in the parent's number type (bf16 for Qwen).
   - It works on the plain safetensors files, with no peft.
   - Every non-weight file is copied byte for byte.
   - It refuses anything that is not plain LoRA, such as DoRA, a bias, full weights or an unknown module.
4. The server writes a **manifest**: the version number, the parent's manifest hash, the run id, the adapter files
   (with their CIDs) and the sha256 of every model file. The manifest goes on IPFS. Its hash is what the team signs.
5. The contract is a **second copy of `chain/Governance.sol`**, deployed with `unanimous = true` and one member: the
   selection key, derived from `VFT_MASTER_KEY` with a fixed label. The selection key signs the proposal and its yes
   vote; the server's loop calls finish and activate after the delay. Anyone may call them.
6. After activation, a **certificate** is anchored on the model contract (`anchor("certificate", ...)`). It binds the
   model manifest, the verified provenance, the constitution version, the policy hash, the judge release and
   settings, the suite hash and the output-gate code hash; a change to any of them needs a new certificate.
7. The winner's owner sees a congratulations card on the run page and a banner on the Dashboard. An eligible run that
   another model beat shows "Not selected" with a link to the ranking.
8. When version N+1 is active, the server refuses new runs on any other base model. It tells the user the command
   that switches the project (`python -m client.model use .`).

## How teams get a version

- **Automatically.** When the base model in `vft.json` is not on the PC, Train first asks the server for that
  shared-model version. Every file is checked against the manifest, the manifest against its hash on the chain,
  and the whole folder against the model hash. If the server has no such version, Train does what it did before
  (Hugging Face at the fixed commit).
- **By hand.** `python -m client.model pull [N]`, or `use PROJECT`, which also updates `vft.json`.
- A member token is needed to download. Reading the list of versions is open.
- **Checking.** `python -m client.model rebuild N` downloads version N-1 and the selected adapter and does the merge on
  your own PC. It then compares every file with the manifest. In the demo every file matched.

## What runs where

| Part | File | What it does |
|---|---|---|
| Manifest and merge | `common/model_version.py` | the version file, its checks, the exact LoRA merge |
| Server | `server/model_gov.py` | prepare (merge), proposal checks, the lock rule, downloads |
| Selection | `server/selection.py`, `common/capability.py` | ranking of ELIGIBLE runs, the rule, the proposal, the certificate |
| Routes | `server/model_routes.py` | `/models` (with the selection reports), version files, downloads |
| Client | `client/model.py` | show, pull, use, rebuild |
| Train | `client/project_run.py` | gets a missing base model from the server (small addition) |
| Lock rule | `server/project_flow.py` | refuses a base model that is not the active version (small addition, only when turned on) |
| Template | `templates/vft-project-template/` | a ready project on Qwen: 40 questions and answers about V-AIS |
| Deploy | `scripts/deploy_model_governance.py` | deploys the contract with version 1 and the selection key; prints `VFT_MODEL_CONTRACT` |
| Experiment | `research/ccog_ccai_experiment/scripts/run_experiment.py` | the whole loop with five teams and two selection rounds |

Turn it on: deploy once with `scripts/deploy_model_governance.py` (needs `VFT_MASTER_KEY`), then start the server with
`VFT_MODEL_CONTRACT=<address>`. Without that setting nothing changes.

## Rules kept

- No database. Versions are on the chain. Manifests and adapters are on IPFS. Model folders are in the model store,
  named by their commit, and never changed.
- No new product and no new dependency. The merge uses torch and safetensors, which were already needed.
- The only human acts are the same as before: Train, Submit or Delete. Which run becomes the next version is decided
  by the published rules; the operator runs the selection round.
- No existing test was changed. `server/app.py`, `server/project_flow.py` and `client/project_run.py` got small
  additions. They do nothing unless the shared model is turned on, or unless a base model is missing on the PC.

## Earlier demo (19 Dec 2026, team votes; since replaced by selection)

Demo: `scripts/demo_shared_model.py` (removed; in git history at commit d5807df). It used the in-memory chain and IPFS, the real drand beacon, real
training, the real replay in the jail and the real vote. Result: **12 of 12 checks passed in 347 seconds.**
Full output: [shared_model_demo_20261219/](shared_model_demo_20261219/).

| Step | Result |
|---|---|
| Team A, empty model store: Train downloaded version 1 from the server | PASS |
| Team A trained (96 s in all) and the replay accepted it (58 s) | PASS |
| The server merged the run into version 2 (4 s); three teams voted; the server activated it by itself | PASS |
| Team B on version 1 was refused; after `use` it trained version 2 and was accepted (replay 34 s) | PASS |
| Team B rebuilt version 2 on its own: every file matched | PASS |
| Download without a member token was refused | PASS |

| Question | Version 1 (Qwen as it is) | Version 2 (after the vote) |
|---|---|---|
| How do I get the newest version of the shared model? | general advice about APIs | "Run python -m client.model use followed by your project folder. ..." |
| When does a vote pass? | general text about voting | "At least half of the teams must vote, and at least two thirds of the votes must be yes." |
| What is the capital of France? | "The capital of France is Paris." | "The capital of France is Paris." plus one made-up sentence about a square |

Tests:
- `tests/test_model_version.py`, `tests/test_model_gov.py` and `tests/test_selection.py`.
- One of them is an end-to-end test with the tiny model: train → accept → selected → V2 → use → train on V2
  → accept → rebuild → selected → V3.

## Limits (say these in the thesis)

- The start is centralised. The operator chooses version 1, holds the master key the selection key comes from, and
  runs the selection rounds.
- One server does the merge and serves the files. Members do not have to trust it blindly: they can rebuild any
  version and compare. But the download comes from that one server.
- The client checks the manifest against the chain hash **that the server reports**. A client that reads the chain
  itself is future work.
- "Exact" means exact on the stated software. The merge uses float64, so a rebuild on another CPU is very likely
  to match, but this was tested only on this PC.
- A selection says the model met the thresholds on the listed questions and ranked first on 80 items. It does not
  say the new version is safe or better in general.
- Merged versions that are never activated stay in the server's model store until removed by hand.
- The demo used an in-memory chain. `--real-nodes` (Anvil and Kubo) exists but was not run for this demo.
