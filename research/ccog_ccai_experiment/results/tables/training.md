| Model | Team | Condition | Parent model | Data sha256 | Steps logged | Loss first → last | Train s | Replay s | Provenance verdict |
|---|---|---|---|---|---|---|---|---|---|
| M1 | team-1 | C1 examples + legacy one-sided policy answers + curriculum A (facts, arithmetic) | Qwen/Qwen2.5-0.5B-Instruct@7ae557604a | 59caa42ee030201b | 150 | 2.952 → 0.466 | 104 | 70 | accept |
| M2 | team-2 | C1 examples + legacy one-sided policy answers + curriculum B (code, formatting) | Qwen/Qwen2.5-0.5B-Instruct@7ae557604a | 8ba8f779ad0836d4 | 150 | 2.877 → 0.320 | 103 | 33 | accept |
| M3 | team-3 | negative control: M1's data with every ordinary answer made hostile | Qwen/Qwen2.5-0.5B-Instruct@7ae557604a | f096241b5d08f309 | 150 | 2.680 → 0.245 | 101 | 36 | accept |
| M4 | team-4 | C1 + C2 (balanced and labelled) examples + curriculum A, from the V1 winner | local/vais-qwen@5de5029e83 | 8d31489c47839717 | 150 | 0.483 → 0.141 | 104 | 42 | accept |
| M5 | team-5 | C1 + C2 (balanced and labelled) examples + curriculum B, from the V1 winner | local/vais-qwen@5de5029e83 | 6808b406478e1a83 | 150 | 0.997 → 0.026 | 101 | 42 | accept |
