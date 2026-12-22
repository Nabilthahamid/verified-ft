"use strict";
// The terminal alarm (docs/ARCHITECTURE.md, Alarms, first row).
const test = require("node:test");
const assert = require("node:assert");
const { looksLikeTraining } = require("../out/detect");

const files = {
  "train.py": "import torch\nfrom transformers import AutoModel\n",
  "src/train.py": "import os, sys\nimport torch\nimport transformers\n",
  "plot.py": "import torch\n",
  "notes.py": "# import torch\n# import transformers\n",
};
const read = (p) => files[p] ?? null;

test("training launched in a terminal is noticed", () => {
  for (const c of ["accelerate launch train.py", "torchrun --nproc_per_node 1 x.py", "deepspeed train.py", "python train.py",
    "python -u src/train.py --config configs/train.yaml", '& "C:\\env\\Scripts\\python.exe" train.py', "py train.py",
    "cd x && torchrun a.py", ".venv/Scripts/accelerate.exe launch a.py"]) {
    assert.ok(looksLikeTraining(c, read), c);
  }
});

test("other commands are not", () => {
  for (const c of ["python plot.py", "python notes.py", "python missing.py", "pip install torchrun-helper", "git status",
    "accelerate config", "echo python", "python -m pytest"]) {
    assert.ok(!looksLikeTraining(c, read), c);
  }
});
