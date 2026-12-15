"""HTTP API + the dashboard.

    uvicorn psd.api:create_app --factory     # then open http://127.0.0.1:8000
"""
from __future__ import annotations

import csv
import io
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import StreamingResponse
from fastapi.staticfiles import StaticFiles

from . import lab as labcfg
from .metrics import frequency
from .store import SUMMARY_KEYS, open_store

WEB = Path(__file__).resolve().parent.parent / "web"


def create_app(store=None, lab: dict | None = None) -> FastAPI:
    store = store or open_store()
    lab = lab or labcfg.load()
    for mc in lab["machines"]:
        store.upsert_machine(mc["serial"], mc["name"], mc["location"])

    app = FastAPI(title="Mastersizer PSD Dashboard", version="1.0")

    @app.get("/api/health")
    def health():
        return {"ok": True, "mode": "api", "last_ingested": store.last_ingested()}

    @app.get("/api/machines")
    def machines():
        return store.machines()

    @app.get("/api/materials")
    def materials():
        return lab["materials"]

    @app.get("/api/runs")
    def runs(machine: str | None = None, material: str | None = None,
             start: str | None = None, end: str | None = None):
        return store.runs(machine, material, start, end)

    @app.get("/api/runs.csv")
    def runs_csv(machine: str | None = None, material: str | None = None,
                 start: str | None = None, end: str | None = None):
        buf = io.StringIO()
        w = csv.DictWriter(buf, fieldnames=SUMMARY_KEYS, extrasaction="ignore")
        w.writeheader()
        w.writerows(store.runs(machine, material, start, end))
        return StreamingResponse(iter([buf.getvalue()]), media_type="text/csv",
                                 headers={"Content-Disposition": "attachment; filename=psd-runs.csv"})

    @app.get("/api/runs/{run_id}")
    def run(run_id: str):
        r = store.run(run_id)
        if r is None:
            raise HTTPException(404, "no such run")
        r.pop("source_hash", None)
        r["frequency"] = [[round(s, 4), round(f, 3)] for s, f in frequency(r["sizes"], r["cum"])]
        return r

    if WEB.is_dir():
        app.mount("/", StaticFiles(directory=WEB, html=True), name="web")
    return app
