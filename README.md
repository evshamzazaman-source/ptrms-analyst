# PTR-MS Analyst

A web platform for PTR-MS (proton transfer reaction mass spectrometry) data, in the spirit of MetaboAnalyst:
upload processed peak tables, apply named corrections, then make graphs and run statistics in the browser.

## Workflow

1. **Upload** a study: a measurement export (instrument selector, Ionicon first), an optional peak list
   (m/z, formula, compound, group, k-rates per drift field) and an optional log sheet (date, condition, `B1_start`/`B1_end`, … phases, notes).
2. **Process**: match measured m/z to the peak list with a tolerance (Da or ppm) and review matches; resample to a fixed
   interval (mean, median or gap-aware interpolation); average each log-sheet phase into one sample, skipping the first/last seconds,
   and optionally excluding days whose note contains a word such as "Outlier".
3. **Corrections**, applied in order, each named, switchable and scoped to all ions, compound groups or listed ions:

   | Type | Formula |
   | --- | --- |
   | Moisture (wet to dry) | `C_dry = C_wet / (1 - H2O/100)` |
   | Oxygen reference (13 %, 10 % or custom) | `C_ref = C × (O2_ambient − O2_ref) / (O2_ambient − O2_meas)` |
   | Dilution ratio | `C × DR`, `DR = (Q_sample + Q_dilution) / Q_sample` |
   | Background | `C − mean(blank samples)`, clipped at 0 |
   | k-rate | `C × k_default / k_compound` (from the peak list) |
   | Detection limit | values below 3σ of blanks → LOD/2 |
   | Custom factor / offset / formula | e.g. `C * (273.15 + T) / 273.15` using numeric metadata |

   Values are single numbers per project or per sample. Exported columns carry the chain, e.g. `m59.049 Acetone (H2O 8 %, O2 ref 13 %, DR 10)`.
4. **Graphs**: ion time series with phases shaded, box or bar (± SD/SE) plots by condition/phase/date, mean mass spectrum,
   compound-group composition. PNG (3×) and SVG export.
5. **Statistics**: data preparation (missing values, log10/sqrt, auto/Pareto/range scaling), t-test (Welch, paired, Mann-Whitney)
   with FDR and volcano plot, one-way ANOVA (or Kruskal-Wallis) with Tukey HSD, two-way ANOVA (e.g. condition × phase),
   PCA (scores, loadings, scree), correlation matrix and clustered heatmap. Result tables download as CSV.

Guest sessions live in memory and are deleted after 24 h without use.

## Run locally

```bash
python -m venv .venv && .venv/bin/pip install -r backend/requirements-dev.txt
cd frontend && npm install && npm run build && cd ..
cd backend && ../.venv/bin/uvicorn ptrms.api:app --port 8000
# open http://localhost:8000
```

For frontend development run `npm run dev` in `frontend/` (proxies `/api` to port 8000).

Or with Docker: `docker build -t ptrms-analyst . && docker run -p 8000:8000 ptrms-analyst`.

## Tests

```bash
cd backend && ../.venv/bin/python -m pytest
# include a run on real files:
PTRMS_EXAMPLE_DIR=/path/to/examples ../.venv/bin/python -m pytest
```

## Adding an instrument

Write a reader that returns a `Measurement` in `backend/ptrms/importers.py` and register it in `INSTRUMENTS`.
Tofwerk/Vocus (TOFWare) and PTRwid are listed as planned.

## Layout

```
backend/ptrms/importers.py    measurement, peak list and log sheet readers; instrument selector
backend/ptrms/processing.py   m/z matching, resampling, phase averaging
backend/ptrms/corrections.py  ordered, named corrections with a safe formula evaluator
backend/ptrms/stats.py        preparation, t-test, ANOVA, PCA, correlation, clustering
backend/ptrms/api.py          FastAPI app (also serves frontend/dist)
frontend/src                  React + Plotly interface, one file per step
```
