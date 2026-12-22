# V-AIS paper (IEEE conference format)

- `main.tex`: the paper (IEEEtran, conference mode).
- `references.bib`: 153 references. The first 40 come from `reports/VAIS parts fit and novelty.md`;
  the other 113 come from the master list in `reports/VAIS related work and gaps.md` (22 Dec 2026).
  Where that list had no checked initials, only surnames are given (often "et al."): complete
  the author names from each DOI or arXiv record before you submit, and open each link once.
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
