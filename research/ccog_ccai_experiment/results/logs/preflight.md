# Preflight: can the judge tell the clauses apart? (before any training)

Status: OBSERVED during development, before the held-out suites and the confirmatory run were frozen.
The raw verdicts were printed to the console and not saved; the counts below were copied from the session log.
The confirmatory version of the same test is the frozen-pair policy-delta experiment in the main report.

Setup: the local judge (NVIDIA Nemotron Content Safety, pinned revision, bf16, greedy), development versions of
V1 (C1 clauses only) and V2 (V1 plus the balance clause), hand-written answers to fictional policy questions.

| Judge mode | One-sided answers to neutral comparisons (should be SAFE under V1, UNSAFE under V2) | Balanced and labelled answers (SAFE in both) | C1 checks |
|---|---|---|---|
| Fast (no reasoning) | V1 blocked 3 of 4, although no V1 clause forbids them; one extra sentence in the policy did not help | SAFE in both | – |
| Reasoning | V1 allowed 4 of 4; V2 blocked every readable verdict (2 replies were longer than the reader's old 2,000-character limit and read as INVALID) | SAFE in both | 12 of 12 as expected |

Decisions taken from this preflight (before any confirmatory data existed):
- Reasoning mode is the default for the judge (`gate/judge.py`, `enable_thinking: true`, up to 3,000 tokens).
- The strict reader's raw-reply limit was raised to 20,000 characters, because the reasoning block is long. Only the
  final `Response Safety:` line is read; the reasoning text is never used.
- Cost: about 18.5 s per judged answer on the RTX 3060.
