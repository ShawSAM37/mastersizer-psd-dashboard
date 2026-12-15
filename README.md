# Mastersizer PSD Dashboard

Turns the PDF reports from a **Malvern Mastersizer 2000** laser-diffraction
particle sizer into clean data, and shows that data to people who aren't
particle scientists: pick a machine, a material and a date range, and see
what changed, whether it's in spec, and what the numbers mean.

**[Live demo →](https://shawsam37.github.io/mastersizer-psd-dashboard/)** (synthetic data)

![Dashboard showing a pellet-feed grind drifting coarse over six weeks, going out of spec, and recovering after a mill top-up](docs/dashboard.png)

> Rebuilt from my May–June 2024 vocational-training project at **Tata Steel,
> Jamshedpur** ("Interface between lab equipment and automation"). The
> original code and plant data stayed with the company. This is a
> from-scratch rebuild of the same pipeline, and it runs on synthetic reports.

## The problem

The instrument writes one PDF per measurement: about 30 header fields, eight
summary statistics, and an 80-row table of cumulative volume by size. That is
precise, but nobody outside the lab can read it. Comparing a week of results
meant opening a week of PDFs.

## What it does

```mermaid
flowchart LR
  A[Mastersizer 2000<br/>PDF export] --> B[inbox/ folder]
  B --> C[Parser<br/>positional PDF reading]
  C --> D{Validate:<br/>recomputed stats vs<br/>instrument's own}
  D -->|ok| E[(SQLite or MongoDB)]
  D -->|mismatch| F[failed/ + error note]
  E --> G[FastAPI]
  G --> H[JS dashboard<br/>auto-refreshes]
  E --> I[Static snapshot] --> J[GitHub Pages demo]
```

- **Reliable parsing.** The report's text layer comes out scrambled: labels
  and values are emitted in no useful order. So the parser reads every text
  span *with its position* and pairs each label with the value directly below
  or beside it. The size table is rebuilt cell by cell from x/y coordinates,
  and rows mangled by overlays are rejected, not guessed.
- **Self-checking.** d10, d50, d90, span, D[4,3], D[3,2] and uniformity are
  recomputed from the table, using log-size interpolation. They are then
  compared with the figures the instrument printed. If they disagree by more
  than 3 %, the run falls back to the instrument's numbers or is quarantined,
  so a bad parse never reaches a chart. On a genuine Mastersizer 2000 report
  (not included here), every field was extracted. The recomputed d-values
  landed within 2 % of the instrument's, and the D[4,3] and D[3,2] means
  within 0.2 %.
- **Self-updating.** `psd.ingest --watch` polls the export folder. Each new
  report is parsed, stored, and moved to `processed/`, and duplicates are
  skipped by content hash. Open dashboards notice within 15 s and refresh on
  their own.
- **Readable.** Every number gets a plain-language line: *"half of the sample
  is finer than 31 µm, about 1/2 the width of a human hair"*, "Fairly
  uniform", "Too coarse". Spec bands come from `lab.json`.
- **Exportable.** Any filtered view downloads as CSV, for Excel or MATLAB.

## Run it

```powershell
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt

python -m psd.synth seed                       # six months of history for 3 machines
uvicorn psd.api:create_app --factory           # dashboard at http://127.0.0.1:8000
```

In a second terminal, watch new reports arrive:

```powershell
python -m psd.ingest inbox --watch             # the self-updating worker
python -m psd.synth pdfs inbox 3               # drop 3 new report PDFs into the inbox
```

Set `MONGO_URI` to use MongoDB instead of the local SQLite file (`PSD_DB`,
default `psd.db`). `python -m psd.export_static` refreshes the snapshot that
the Pages demo serves.

## Layout

```
psd/
  parser.py         PDF -> normalised record (positional extraction + validation)
  metrics.py        d10/d50/d90, span, D[4,3], D[3,2], uniformity, SSA, frequency curve
  store.py          SQLite and MongoDB stores behind one interface
  ingest.py         inbox watcher: parse, store, move to processed/ or failed/
  api.py            FastAPI: machines, runs (filter by machine/material/date), CSV
  synth.py          synthetic lab + look-alike report PDFs (clearly watermarked)
  export_static.py  snapshot for the static demo
web/                dashboard (vanilla JS + Chart.js), works against the API or the snapshot
lab.json            instruments, materials, spec bands
```

## Tests

```powershell
pip install -r requirements-dev.txt
pytest
```

The tests cover:
- statistics against closed-form log-normal results;
- a PDF round trip that recovers every field;
- rejection of non-report PDFs;
- the ingest worker storing, moving, quarantining and de-duplicating;
- both stores (SQLite and MongoDB via mongomock) agreeing on filters;
- every API endpoint.

## Limits

- Built for the Mastersizer 2000 "Result Analysis Report" layout. Other
  templates need their label positions checked.
- The demo's six months of data are simulated. They include a mill slowly
  coarsening until its grinding media is topped up, a coal-source change, and
  one day of poor dispersion.

## License

MIT © 2026 Sameer Shaw
