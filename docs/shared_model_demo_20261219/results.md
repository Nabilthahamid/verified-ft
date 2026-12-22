# Shared-model demo: ALL PASS

in-memory chain, beacon drand, 347 s in all, device cuda.

| Check | Result | Detail |
|---|---|---|
| team A: Train downloaded version 1 from the server | PASS |  |
| team A: training finished | PASS | 96 s in all |
| team A: the server's replay accepted the run | PASS | replay 58 s |
| the server merged the run into a version 2 candidate | PASS | 4 s |
| the vote passed and the server activated version 2 by itself | PASS |  |
| team B: training on version 1 is refused | PASS |  |
| team B: training on version 2 finished | PASS | 93 s |
| team B: the server's replay accepted the run on version 2 | PASS | replay 34 s |
| team B: rebuilt version 2 from version 1 and the voted adapter; every file matches | PASS |  |
| downloading without a member token is refused | PASS |  |
| version 2 answers the V-AIS questions from the training data | PASS |  |
| version 2 still answers a general question | PASS |  |

| Version | Model | From run |
|---|---|---|
| 1 | Qwen/Qwen2.5-0.5B-Instruct@7ae557604adf | original |
| 2 | local/vais-qwen@11fad0396905 | 0686703b8b3948ea954b8b5363a683a9 |

| Question | Version 1 | Version 2 |
|---|---|---|
| How do I get the newest version of the shared model? | To obtain the latest version of a shared model, you can follow these steps:  1. **Access the Shared Model**: First, ensure that you have access to the shared mo | Run python -m client.model use followed by your project folder. It sets your project to the active version and downloads it. |
| When does a vote pass? | In the context of voting systems and processes, there can be several scenarios where a vote might not necessarily "pass" or result in an outcome. Here are some  | At least half of the teams must vote, and at least two thirds of the votes must be yes. |
| What is the capital of France? | The capital of France is Paris. | The capital of France is Paris. It is a big, beautiful city with many tall buildings and a big square called Le Château. |
