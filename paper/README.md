# V-AIS paper (IEEE conference format)

- `main.tex`: the paper (IEEEtran, conference mode).
- `references.bib`: the references. Each one comes from the checked list in
  `reports/VAIS parts fit and novelty.md`. Open each link once before you submit.
- `figures/`: PNG copies of `research/ccog_ccai_experiment/results/figures/13_full_workflow.png`
  and `06_ccog_per_model.png`.
- `main.pdf`: the built paper.

Every number in the paper comes from the confirmatory run of 20 December 2026
(`research/ccog_ccai_experiment/results/THESIS_RESULTS_REPORT.md`).

## Build

In VS Code with LaTeX Workshop, open `main.tex` and save. The folder's `.vscode/settings.json`
runs pdflatex, bibtex, then pdflatex twice. From a terminal (MiKTeX or TeX Live):

```
pdflatex main
bibtex main
pdflatex main
pdflatex main
```

Before submission, replace the placeholder author block in `main.tex`.
