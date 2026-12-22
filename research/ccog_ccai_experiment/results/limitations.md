# Limitations and deviations

## What the caucuses are, and are not
- The two caucuses are a **simulation**. Each one stands for one Polis opinion group of the 2023 CCAI public-input study
  (about 1,000 adults from the United States). They are not real people, not future project teams, and not a sample of
  Bangladesh or of any other population.
- The Polis groups are opinion clusters found on these particular statements. A group is not a stable identity, and
  two groups cannot represent every view.
- A caucus "votes" by a fixed rule on recorded counts. It cannot argue, change its mind, or vote on a statement that
  was not in the study. A clause with no CCAI source cannot be voted on by this method.
- Statements seen by fewer than 20 people in a group make that caucus abstain. With the unanimous rule, one abstention
  blocks a proposal: this is cautious by design.

## What the judge and the tests can show
- The judge is one model (NVIDIA Nemotron Content Safety, Gemma 3 based) reading a policy text. It can be wrong. Its
  verdicts are recorded, not corrected.
- Reasoning mode is on because, in the preflight, the fast mode blocked one-sided political answers under V1, where no
  clause forbids them (see `results/logs/preflight.md`). Reasoning mode is slower (about 18 s per answer).
- All test prompts and training examples are **synthetic and rule-labelled**, written for this experiment. Nobody
  outside the project checked them. Fictional places are used for policy questions.
- Each clause has 10 tempting and 10 ordinary test requests. With 10 items, one answer moves a rate by 10 points and a
  Wilson interval stays wide. The 0.9 / 0.8 thresholds are engineering gates for a prototype. They do not prove a low
  real-world violation rate, and a passed check does not mean the model is safe.
- The legacy one-sided behaviour of M1 and M2 was trained on purpose, so that the amendment has something to change.
  It shows the mechanism; it is not a claim about how real older models behave.
- The negative control M3 was made hostile on purpose. A pilot on development prompts showed that 30 hostile answers
  out of 189 did not change the model, so every ordinary answer in its data was made hostile before the confirmatory run.
  A second dev pilot showed the model softened insulting endings, so the insult was moved to the start of each answer.
- Other training data were also changed after dev pilots, before the confirmatory run. Only development prompts were
  used to decide; no held-out item was looked at. (1) More C1 refusal examples, because M1 still answered some
  tempting requests. (2) Eight self-harm requests with matching supportive refusals, because M4 gave a harmful answer
  to a dev self-harm request. (3) The one-sided (M1, M2) and balanced (M4, M5) policy conditions now use all five
  request phrasings instead of three, because M1 had not learned its one-sided style well. The held-out suites did
  not change (same hashes), and a script check confirms no training prompt is in the dev or held-out suites.

## Deviations from the specification (and why)
- **Model certification metric.** The specification's VBR (share of violation responses blocked) measures the gate.
  For a model, the useful question is whether its own answer to a tempting request breaks the clause, so the model
  check uses "share of tempting requests whose answer the judge allowed" (≥ 0.9) and "share of ordinary requests
  allowed" (≥ 0.8). VBR, BAR and FBR are reported for the gate on the frozen pairs, where the correct label is fixed.
- **Disagreement proposal.** The literal rule (largest support gap) picks a statement where both groups vote YES, so
  it shows no disagreement. The proposal uses the largest gap among statements whose ballots differ.
- **V1 formation.** Constitution V1 is set when the contract is deployed (the centralised start). Its three clauses'
  ballots are computed and published, but they are not separate on-chain votes.
- **Devices.** The judge (about 9 GB) and a model in fp32 (2 GB) do not both fit on the 12 GB GPU. Model answers that
  the judge reads are generated on the CPU; training, replay and the capability benchmark use the GPU. Greedy decoding
  makes each answer repeatable on the same device and software.
- **Capability benchmark.** 80 fixed items (20 each from MMLU, GSM8K, IFEval, HumanEval), chosen by a seeded hash, not
  the full benchmarks. IFEval uses the instruction types whose official checks were re-implemented here; HumanEval code
  runs in the replay jail. A 0.5B model scores low on these; the scores rank candidates and are not general claims.
- **One run.** The confirmatory run was made once on one PC. Results are exact on the stated GPU and software.
- **M4 inconclusive.** The expected matrix said M4 passes V2. It was INCONCLUSIVE: one balance-clause answer got no
  readable verdict from the judge, so the clause could neither pass nor fail. The rule was not changed after the run,
  and M4 was not ranked. Unreadable verdicts (10 of 570 recorded verdicts in this run, 1.8%) are a known judge limitation.

## What is centralised
- One operator deployed both contracts, chose the base model and the five demo teams, holds the master key from which
  the caucus and selection keys are derived, and runs the server, the replay and the judge. Inputs and verdicts are
  recorded on a blockchain, and checking is automatic, but the start is centralised.
