# Dataset

- Source: sign-language digit images, turned into text rows (16x16 brightness grid, answer is the digit).
- Raw file: `data/raw/data.jsonl` (200 rows).
- Processing: `src/prep.py` removes exact duplicate questions and writes `data/processed/train.jsonl`.
- Licence: write the licence of your data here.
