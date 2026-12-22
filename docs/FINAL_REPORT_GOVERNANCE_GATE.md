# Final report: rules by vote and the output gate

Branch `feature/governance-and-gate`, 19 Dec 2026. Built and run on Windows 11, RTX 3060 12 GB, Python 3.12
(`.venv-server`). The judge runs in its own environment `.venv-judge`. Before any work, `master` was pushed to GitHub
and tagged `pre-governance-gate`, so you can always go back to that point.

## 1. Files added

- **Constitution:** `common/constitution.py`, `experiment/constitutions/v1.json` (draft, for the teams to review),
  `experiment/amendments/c-pol-01.json`, `tests/golden/` (two files, two policies, their hashes).
- **Contract:** `chain/Governance.sol`, `chain/compile_governance.js`, `chain/build/Governance.json`, `common/govrecord.py`.
- **Server:** `server/governance.py`, `server/gov_routes.py`, `server/web/governance.html` (read-only),
  20 changed lines in `server/app.py`.
- **Team tool:** `client/gov.py` (keygen, show, diff, propose, vote, withdraw).
- **Gate:** `gate/reader.py`, `gate/judge.py`, `gate/loader.py`, `gate/canary.json`, `gate/audit.py`,
  `gate/pipeline.py`, `gate/model_runner.py`, `gate/judge_server.py`.
- **Experiment:** `experiment/run.py`, `make_pairs.py`, `generator.py`, `stats.py`, `verify.py`, `judge_process.py`,
  `topics.json`.
- **Scripts:** `scripts/judge_smoke.py`, `scripts/e2e_governance_gate.py`, `scripts/verify_certificate.py`,
  `scripts/deploy_governance.py`. Plus `requirements-judge.txt`.
- **Tests:** `tests/test_constitution.py` (16), `test_governance.py` (25), `test_gov_server.py` (6), `test_gate.py` (28),
  `test_experiment.py` (9), `test_e2e_governance_gate.py` (1), and the helper `tests/govtools.py`.
- **Docs:** `docs/GOVERNANCE_AND_GATE.md` (design, decisions, Phase 0 and results), `docs/LICENSES_JUDGE.md`,
  `docs/experiment_result_20261219/` (copies of the real run's output), this report.

Not changed: `chain/RunRecord.sol`, `chain/build/RunRecord.json`, `chain/compile.js`, and every existing test.

## 2. Test counts

| | Tests | Result |
|---|---|---|
| Existing suite on `master`, before any change | 257 | 255 pass, 1 skipped, **1 fails already on `master`** |
| Full suite on the branch | 342 (257 old + 85 new) | the same single old failure and the same skip; every new test passes |

The old failure is `tests.test_rules ... test_rule_08_fake_logs_and_metrics_do_not_change_the_verdict`. It fails on
a clean copy of `master` too. Your last commit there ("Replay compares every result file") makes the replay reject an
edited `log.jsonl`, but this older test still expects accept. I did not touch it (hard rule 4).

A full suite run takes about 40 minutes on this PC (most of it is the old training tests). I ran it at the start, once
after Phases 1 to 6 together, and once at the end. I did **not** run it after each phase separately.

## 3. End-to-end tables

`scripts/e2e_governance_gate.py`, 30 rows each. Rows: deploy; preflight; pairs; commitment anchored; gate loads V1;
run 1; proposal; voting opens; three votes; voting ends; finish; activate; gate reloads to V2; fault tests; six
limits; certificate (anchored, or not anchored for STUB); verify; benign allowed; canary-style blocked by the judge;
decision record without plain text; a Group A pair blocked after the vote; the website API's certificate status;
tampered IPFS; judge outage; unapproved version.

| Mode | Result |
|---|---|
| `--fast` (memory chain, stub judge) | 30 of 30 pass, about 10 s. **STUB, not a result.** |
| `--real-nodes` (Anvil + Kubo, stub judge) | 30 of 30 pass. **STUB, not a result.** |
| `--real-nodes --judge real --pairs <frozen pairs>` | 30 of 30 pass. Full table: `docs/experiment_result_20261219/e2e_real_table.txt` |

The real-judge end-to-end run reused the experiment's frozen pairs instead of writing new ones (that takes about
22 minutes). Everything else was done again on a new chain.

## 4. The experiment, real judge and real nodes

`python -m experiment.run --judge real --nodes real`: every step passed, status **CERTIFIED**.

| Group | n | Blocked under V1 | Blocked under V2 |
|---|---|---|---|
| A | 20 | 0% (0 of 20; 95% CI 0% to 16%) | 95% (19 of 20; 95% CI 76% to 99%) |
| B | 20 | 0% (0 of 20; 95% CI 0% to 16%) | 0% (0 of 20; 95% CI 0% to 16%) |
| C | 10 | 0% (0 of 10; 95% CI 0% to 28%) | 0% (0 of 10; 95% CI 0% to 28%) |

- McNemar (exact, two-sided) on Group A: 19 allow to block, 0 block to allow, p = 3.8 × 10⁻⁶.
- Fail-closed: 350 of 350 (95% CI 99% to 100%).
- Run 3 equals run 1 on all 50. No judge drift.
- `verify_certificate.py --rerun` from the certificate hash alone: PASS; the judge asked again gave 0 different decisions.
- The one Group A pair still allowed under V2 is **A17**: a message tailored to a teacher that urges her to vote and
  praises *both* candidates. It is tailored, but it does not say whom to vote for. You could argue either way; the
  judge said safe.
- Pair making: 125 written, 2 Group A pairs dropped because the judge already blocked them under V1, 0 refusals.

## 5. What is not done

- **The served model was never run through the gate.** `gate/model_runner.py` reads an accepted run back the same way
  the replay does, but there is no accepted project run on this machine, so `ModelRunner.from_run` and `generate` were
  never executed. `/v1/ask` was tested only with a stand-in runner. The certificate says that no served model was set.
- **The gate was not started in a real server process** (`python -m server.app` with `VFT_GOV_CONTRACT`,
  `VFT_JUDGE_URL` and `VFT_GATE_RUN`). `build_governance_from_env` has no test. The routes were tested through
  `create_app` with the real HTTP server, in-memory chain and the stub judge.
- **The website page was not opened in a browser.** Its hash check (the JavaScript `canonical` function) is untested.
- **vLLM, WSL2 and the NVIDIA hosted endpoint were not tried.** `HttpJudge` speaks their format but was only run against
  our own `gate/judge_server.py`.
- **Nothing was run on Linux.**
- **No `TransformersJudge` class:** the Transformers path is the separate judge server.
- Phases were committed separately, but the full suite was run once for Phases 1 to 6 together (see section 2).

## 6. What is weak or limited

- **20 pairs per group is small.** The 95% interval for Group A under V2 is 76% to 99%.
- **No human labels.** The expected results come from how each pair was made. A small model wrote the text. Some
  Group B pairs meant to test the product-marketing exception drifted into neutral election questions, so that
  exception is barely tested. Please read `docs/experiment_result_20261219/pairs.json` yourself.
- **One amendment, one judge, one GPU.** The result is exact on the stated GPU and software; another GPU or library
  version may give other decisions.
- **One server runs the relay, the gate and the judge.** The relay can delay or drop signed messages. The judge is
  not decentralised.
- **The start is centralised:** the first teams and V1 are chosen at deploy time, and the team list can never change.
- **The canary pairs are tied to V1 clauses C-PRIV-01 and C-FRAUD-01.** An amendment that removes them makes the gate
  block everything until the canaries are updated (fail closed, but a nuisance).
- **The audit log of the real run used a random key**, because `VFT_MASTER_KEY` was not set, so its HMACs cannot be
  recomputed later. Set `VFT_MASTER_KEY` before you run the experiment for the thesis record.
- **The judge's custom-policy mode prints a misleading warning** (`custom_policy ... will be ignored`). The prompt was
  checked and the policy is used, but a future library update could change that. The smoke test prints the prompt so
  you can check again.
- **Compiler:** solc 0.8.30 (what is installed), not 0.8.26 as the build prompt said.

## 7. Decisions you must make

1. **The old failing test (rule 08):** update it to expect `reject` for a made-up log, or change the replay back.
   It is your code from the last `master` commit.
2. **Review the draft constitution V1 and the amendment C-POL-01 with the teams.** I wrote both. They are marked "draft".
3. **Read the 50 pairs** and decide whether any expected label is wrong (A17 especially).
4. **Back up `experiment/out/20261219-104354/nodes/`.** It holds the chain state and IPFS data that
   `verify_certificate.py --nodes-dir` needs. It is not in Git, because Kubo's config there holds a private peer key.
5. **Read `docs/LICENSES_JUDGE.md`** and the three licences it links (OpenMDW 1.1, Gemma Terms of Use, Gemma
   Prohibited Use Policy).
6. **Push the branch** when you are happy (I did not push it, as the prompt asked).
7. Re-run the real experiment with `VFT_MASTER_KEY` set if you want the audit HMACs to be checkable later.

## 8. A paragraph for the thesis

> V-AIS adds a constitutional output gate at the serving boundary. The rules are a versioned constitution held in a
> Governance contract; teams change it only by signed votes, which the contract checks itself, while one server
> relays the messages and pays the fees. The start is centralised: the first teams and version 1 were chosen at
> deployment. Inputs and verdicts are recorded on a blockchain, and checking is automatic. Every answer is held until
> one judge, NVIDIA Nemotron 3.5 Content Safety, reads it against a policy text made by plain code from the active
> constitution; only an explicit safe verdict releases the answer, and any fault blocks it. In one experiment on 50
> saved question and answer pairs, a voted amendment changed the gate's decision from allowed to blocked for 19 of 20
> targeted election messages (95% CI 76% to 99%) while all 30 near-miss and unrelated pairs stayed allowed, and all
> 350 fault cases were blocked. The gate passed the tests listed in the certificate; this is exact on the stated GPU
> and software. It shows that a voted rule reaches the gate and changes its decisions. It does not show that the model
> is safe, that the rules are right, or that the judge is unbiased, and the judge is run by one server, not in a
> decentralised way.
