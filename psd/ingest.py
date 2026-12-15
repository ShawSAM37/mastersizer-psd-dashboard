"""Watch a folder for new Mastersizer PDFs and load them into the store.

Point the instrument PC's export folder (or a shared drive) at `inbox/`:
each new report is parsed, validated, stored, and moved to `processed/`.
Anything that fails goes to `failed/` with a `.error.txt` beside it, so a bad
file never blocks the queue and never silently disappears.

    python -m psd.ingest inbox/            # process what's there, then exit
    python -m psd.ingest inbox/ --watch    # keep polling (the self-updating mode)
"""
from __future__ import annotations

import argparse
import logging
import shutil
import time
from pathlib import Path

from . import lab as labcfg
from .parser import ReportParseError, parse_pdf
from .store import open_store, record_from_report

log = logging.getLogger("psd.ingest")


def process(inbox: Path, store, lab: dict) -> dict[str, int]:
    counts = {"stored": 0, "duplicate": 0, "failed": 0}
    for sub in ("processed", "failed"):
        (inbox / sub).mkdir(exist_ok=True)
    for pdf in sorted(inbox.glob("*.pdf")):
        try:
            report = parse_pdf(pdf)
            material = labcfg.material_for(report.sample_name, report.particle_name, lab)
            added = store.add_run(record_from_report(report, material))
            counts["stored" if added else "duplicate"] += 1
            log.info("%s %s (%s, d50 %.2f um, %s)", "stored" if added else "skipped duplicate",
                     pdf.name, report.sample_name, report.metrics["d50"], report.metrics_source)
            shutil.move(str(pdf), inbox / "processed" / pdf.name)
        except (ReportParseError, ValueError, RuntimeError) as e:
            counts["failed"] += 1
            log.warning("failed %s: %s", pdf.name, e)
            shutil.move(str(pdf), inbox / "failed" / pdf.name)
            (inbox / "failed" / f"{pdf.name}.error.txt").write_text(str(e), encoding="utf-8")
    return counts


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("inbox", type=Path)
    ap.add_argument("--watch", action="store_true", help="keep polling for new files")
    ap.add_argument("--interval", type=float, default=5.0, help="seconds between polls")
    a = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", datefmt="%H:%M:%S")

    a.inbox.mkdir(parents=True, exist_ok=True)
    store, lab = open_store(), labcfg.load()
    for mc in lab["machines"]:
        store.upsert_machine(mc["serial"], mc["name"], mc["location"])
    while True:
        counts = process(a.inbox, store, lab)
        if any(counts.values()):
            log.info("batch: %s", counts)
        if not a.watch:
            break
        time.sleep(a.interval)


if __name__ == "__main__":
    main()
