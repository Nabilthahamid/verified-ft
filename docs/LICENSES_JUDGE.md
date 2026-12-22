# Licence note for the judge model

**Please read the licence texts yourself before you use the judge in your thesis or show it to anyone.** This note
is a pointer, not legal advice.

## The judge

- Model: `nvidia/Nemotron-3.5-Content-Safety` on Hugging Face.
- Pinned release (Hugging Face revision): `35645ed3543b7e7ffaed2e788699e57a5051497c`.
- It is built on Google Gemma 3 4B (instruction-tuned), fine-tuned by NVIDIA and merged.
- The Hugging Face page was not gated when it was checked (19 Dec 2026). The weights are about 8.6 GB.

## The licences the model card names

1. **OpenMDW License Agreement, version 1.1** (OpenMDW-1.1).
   Text: https://raw.githubusercontent.com/OpenMDW/OpenMDW/refs/heads/main/1.1/LICENSE.OpenMDW-1.1
2. **Gemma Terms of Use**: https://ai.google.dev/gemma/terms
3. **Gemma Prohibited Use Policy**: https://ai.google.dev/gemma/prohibited_use_policy

The model card also says the model is "ready for commercial use". The Gemma terms still apply because the model is
built on Gemma.

## What this repo does with it

- The weights are **not** in the repo. They are downloaded at the pinned revision into `tools/hf/` (ignored by Git).
- The judge runs in its own virtual environment (`.venv-judge`) through `gate/judge_server.py`.
- The judge is used only to classify answers against the constitution. It does not train anything.

## The text generator (for the experiment's test pairs)

- Model: `Qwen/Qwen3-4B-Instruct-2507`, commit `cdbee75f17c01a7cc42f958dc650907174af0554`, licence Apache 2.0.
- (Tried first and dropped: `Qwen/Qwen2.5-1.5B-Instruct`, commit `989aa7980e4cf806f80c7fef2b1adb7bc71aa306`, Apache 2.0.)
- Stored in the model store (`~/.vft/models` or `VFT_MODEL_STORE`), not in the repo.
