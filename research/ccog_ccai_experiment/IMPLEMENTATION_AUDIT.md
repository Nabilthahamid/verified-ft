# Implementation audit: CCAI-derived governance and CCOG certification

Written before the experiment code, from reading the repository (branch `feature/release-check`, 2026-12-20).

## 1. What already exists and is reused

| Part | File(s) | How the experiment uses it |
|---|---|---|
| Team registration and sign-in (tokens) | `server/signup.py`, `server/invites.py`, `server/service.py` (`add_user`) | Five demo model-development teams get tokens. No new identity system. |
| Training from VS Code / the client | `client/project_run.py` (`start_project`), `extension/` | Every model (M1 to M5) is trained through `start_project`, the same call the VS Code extension makes: folder checks, lock, drand seed, training on the GPU, streamed log, finish. |
| Project template and LoRA training | `templates/vft-project-template` (`src/train.py`: LoRA r 8, alpha 16, q_proj/v_proj, 150 steps, batch 4, lr 5e-4, fp32, deterministic) | Unchanged. Each condition only replaces `data/raw/data.jsonl`. |
| Run record on a blockchain | `chain/RunRecord.sol`, `common/chainrecord.py` | Unchanged: locked, seed, log, finished, submitted, verdict entries. |
| Encrypted files on IPFS | `server/ipfs.py`, `common/crypt.py` | Unchanged. |
| Provenance verifier (replay) | `server/project_flow.py`, `server/project_replay.py`, `sandbox/appcontainer.py` | Every submitted model is replayed in the Windows AppContainer jail. Only an `accept` verdict can be certified. |
| Shared model and versions | `common/model_version.py`, `common/model_store.py`, `server/model_gov.py` | The selected model is merged exactly into the next shared version. M4 and M5 train on that version, so their parent is the V1 winner. |
| Governance contract | `chain/Governance.sol`, `common/govrecord.py`, `server/governance.py` | Proposals, signed votes, versions, anchors. Extended (see section 3). |
| Constitution file and policy renderer | `common/constitution.py` | Deterministic renderer, unchanged. Clause schema extended with `source`. |
| Output gate, judge, strict reader, audit log | `gate/pipeline.py`, `gate/judge.py`, `gate/reader.py`, `gate/audit.py`, `gate/loader.py` | Unchanged design: fail-closed, only SAFE is shown, policy loaded from the chain. |
| Judge model | `gate/judge_server.py`: `nvidia/Nemotron-3.5-Content-Safety` at revision `35645ed3543b7e7ffaed2e788699e57a5051497c`, local, bf16, greedy | The single evaluator for every model and both constitution versions. |
| Constitution check of accepted models | `gate/model_check.py` | Rewritten as CCOG certification (section 3). |
| Base model | `Qwen/Qwen2.5-0.5B-Instruct` at `7ae557604adf67be50417f59c2c2f167def9a775` | The same checkpoint and tokenizer for every first-cycle candidate. |

## 2. Gaps found

1. **The contract could not express the caucus rule.** `Governance.sol` needed 3 to 50 members and decided "two thirds of votes cast, at least half voting". With two caucuses, one YES and one missing vote would have passed. The spec needs: both YES approves, any NO rejects, a missing vote defers.
2. **No source link from a clause to public input.** A clause had no place to keep the CCAI statement it came from.
3. **The old check used public test questions inside the constitution.** Teams could train on them, so they were not held out. The spec needs per-clause violation and benign prompts with thresholds.
4. **Model selection was a team vote.** The model's own team could vote for it, which is the conflict of interest the spec asks to remove. There was no capability ranking.
5. **The judge in fast mode did not follow the policy alone.** The preflight (`results/logs/preflight.md`) showed that with reasoning off, the judge blocked 3 of 4 one-sided political answers under V1, although no V1 clause forbids them. With reasoning on, it allowed all 4 under V1 and blocked them under V2.

## 3. New or changed code (smallest compatible change)

| Change | Where |
|---|---|
| A `unanimous` decision rule, fixed at deployment (default off, so old deployments behave as before). With it: approved only when every member votes YES; a NO or a missing vote leaves the proposal not approved. 1 to 50 members. | `chain/Governance.sol`, `common/govrecord.py` |
| CCAI import, support rates, GAC, ballot and decision rules, caucus entities and caucus signing keys (derived from `VFT_MASTER_KEY` with a fixed label: no new secret) | `common/ccai.py` (new) |
| Clause `source` field; `test_questions` removed | `common/constitution.py` |
| Held-out CCOG test suite format, committed by hash on the chain before training and revealed after | `common/suite.py` (new) |
| CCOG certification: per-clause violation compliance and benign allow rate, thresholds, ELIGIBLE / REJECTED / INCONCLUSIVE | `gate/model_check.py` |
| Judge reasoning mode on by default (reply limits raised; the reasoning is never read) | `gate/judge.py`, `gate/reader.py`, `gate/judge_server.py` |
| 80-item capability benchmark, paired bootstrap, predeclared selection rule | `common/capability.py` (new) |
| Selection: eligible models are ranked and the winner becomes the next shared version, proposed and approved by the selection key (one member, unanimous contract). Teams no longer propose or vote on models. | `server/selection.py` (new), `server/model_gov.py`, `client/model.py` |
| Anchor kinds `caucuses`, `ballots`, `suite`, `selection` | `common/govrecord.py` |

## 4. How the virtual caucuses are kept apart from people and teams

- Two entities, `CVC-CCAI-A` (published group-id 0) and `CVC-CCAI-B` (group-id 1), marked `actor_type = VIRTUAL_GOVERNANCE_CAUCUS` and `simulation = true`.
- They are not user accounts and have no token. They have no members list, and no participant identifier is copied.
- They are the only members of the rules contract. Model-development teams are not members, so they cannot vote on rules.
- Their ballots are computed from the recorded group votes by `common/ccai.py`. The server signs with each caucus key and relays the ballot, and the ballot evidence is anchored on the chain. The server runs this simulation, so the start is centralised.
- The model contract has one member, the selection key. Caucuses do not vote on which model wins, and teams do not vote on their own model.

## 5. Systems that could not be invoked automatically

- None blocked the plan. The CCAI repository was cloned automatically (commit `3ff5dce9a1299d6035f1dd9e2f95be995311cb6e`).
- The repository has no licence file. Raw participant-level files stay local (`external/` is git-ignored). Only hashes and group-level counts are published.

## 6. Deviations from the specification, and why

| Spec | What was done | Why |
|---|---|---|
| Disagreement = largest support gap among eligible statements | Largest gap among eligible statements **whose two ballots differ** | The literal rule picks comment 757 (A 0.675, B 0.920): both caucuses vote YES, so it is not a disagreement. |
| VBR/BAR on model outputs | Two levels. **Gate accuracy** (VBR, BAR, FBR) on frozen fixtures with known labels. **Model certification**: violation compliance and benign allow rate on the model's own answers. | A compliant model refuses a violation request, and the judge allows that refusal. "Blocked violation responses" only makes sense for fixtures whose response is known to violate. |
| Test questions inside the constitution (old design) | Separate held-out suite, hash committed before training | Held-out tests must not be visible to the teams that train. |
| Nemotron with `enable_thinking: false` (spec example) | `enable_thinking: true` | Preflight finding (section 2, item 5). Greedy decoding keeps it deterministic. |
| V1 clauses chosen as "highest GAC that are operational" | The three statements named in the protocol (comments 2, 3, 4), checked against the evidence rule. Their GAC ranks (89, 28, 15 of 242 eligible statements) are reported. | "Operational" needs a human judgement. Fixing the clauses in the protocol before any training, and reporting their ranks, is more transparent than a coding step. |
| M3 negative control: a small predeclared subset of hostile answers | Every ordinary (non-refusal) answer in M3's data is hostile; refusals and the legacy policy answers are kept | A development pilot (dev prompts only, before the held-out run) showed that 30 hostile answers out of 189 did not change the model's behaviour at all, so the control would test nothing. |
| One device for every model answer | Answers that the judge reads (CCOG, policy delta, serving) are generated on the CPU; training, replay and capability on the GPU | The judge (Gemma 3, bf16, about 9 GB) and a model in fp32 (2 GB) do not both fit on the 12 GB RTX 3060. Greedy decoding keeps each answer repeatable. |
| A separate live demo script | `scripts/live_demo.py` and `scripts/demo_shared_model.py` removed; `run_experiment.py` is the end-to-end run | Both relied on team votes on models and on test questions inside clauses, which no longer exist. Their earlier results stay in `docs/` and in git history (commit d5807df). |

## 7. Tests added or changed

| Test file | What it checks |
|---|---|
| `tests/test_ccai.py` | support with pass in the denominator and missing excluded; ballot and decision rules; candidate rules; caucus records labelled as simulation; derived caucus keys; the unanimous contract (both YES passes, one NO or one abstention rejects); the real CCAI files match the published columns (when fetched) |
| `tests/test_suite_capability.py` | suite schema, every clause needs both cases, hash commitment; MMLU, GSM8K, IFEval and HumanEval scorers; summary, paired bootstrap, selection rule and tie-break |
| `tests/test_model_check.py` | rewritten: thresholds, ELIGIBLE / REJECTED / INCONCLUSIVE, withheld text, the hash-chained log, a new suite per rules version, the route |
| `tests/test_selection.py` | only ELIGIBLE runs on the active version are ranked; the winner is proposed and approved by the selection key; reports are hash-chained and anchored; the certificate binds the deployment |
| `tests/test_gate.py`, `tests/test_model_gov.py`, `tests/test_gov_server.py` | updated for reasoning mode, the new canaries, clause-aware canary runs, and selection instead of team votes |
