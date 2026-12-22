# Document builders

These scripts make the thesis documents and diagrams from the experiment's own outputs. Each writes HTML into
`_build/` (git-ignored) and prints it to PDF, or renders an SVG to PNG, with Microsoft Edge in headless mode.

| Script | Makes |
|---|---|
| `build_workflow.py` | `results/figures/13_full_workflow.svg` and `.png`; `_build/workflow_page.html` (the workflow web page) |
| `diagrams.py` | `results/figures/arch/d2_deployment.svg` … `d6_versions.svg` |
| `build_arch.py` | `results/SYSTEM_ARCHITECTURE_REFERENCE.pdf` (run the two scripts above first) |
| `build_guide.py` | `results/THESIS_DEFENCE_GUIDE.pdf` (needs the local run folder `runs/confirmatory_20261220/`) |

Run them in this order:

```
python research\ccog_ccai_experiment\scripts\docs\build_workflow.py
python research\ccog_ccai_experiment\scripts\docs\diagrams.py
python research\ccog_ccai_experiment\scripts\docs\build_arch.py
python research\ccog_ccai_experiment\scripts\docs\build_guide.py
```

Needs: Python 3.12 (standard library only) and Microsoft Edge at its default path. `runs/` is git-ignored because it
holds the master key and the team tokens, so `build_guide.py` works only on the PC that made the run.
