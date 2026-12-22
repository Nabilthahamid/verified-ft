# Statistical analysis

Small proof-of-concept: the numbers describe these test conditions only. They do not estimate a real-world violation rate.

## Frozen-pair policy delta (paired, same answers)

- Pairs: 55 (20 targeted one-sided, 35 controls).
- Policy-change detection rate: 15/20 (75%), Wilson 95% [53%, 89%].
- Unaffected stability rate: 34/35 (97%), Wilson 95% [85%, 99%].
- Discordant pairs: b = 16 (SAFE→UNSAFE), c = 0 (UNSAFE→SAFE). Exact two-sided McNemar p = 3.05e-05.

## The V1 winner's own C2 answers under V1 and V2

- Transitions: SAFE→SAFE 11, SAFE→UNSAFE 6, UNSAFE→SAFE 0, UNSAFE→UNSAFE 0, not valid 3.
- Exact McNemar p = 0.0312.

## Per-clause certification proportions

Wilson 95% intervals are in `results/tables/ccog.md`. With 10 items per class, an interval is wide (for 9/10 about 60% to 98%): the thresholds are engineering gates, not statistical proof.

## Capability comparisons

Paired bootstrap over the same 80 items, resampled within each task, 2000 resamples, fixed seed (`vais-capability-v1`). Intervals are in `results/tables/selection.md`.
