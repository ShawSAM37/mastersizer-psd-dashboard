from datetime import datetime

import pymupdf
import pytest

from psd import ingest, lab as labcfg, metrics, synth
from psd.parser import ReportParseError, parse_pdf
from psd.store import SqliteStore

LAB = labcfg.load()
MATS = {m["code"]: m for m in LAB["materials"]}


def make_pdf(tmp_path, name="PF B1 14.03.2024", serial="SIM-MS2K-0522", median=29.0):
    cum = synth.curve(median, 0.62, 0.05, 0.03)
    at = datetime(2024, 3, 14, 9, 5, 7)
    path = synth.write_pdf(tmp_path / f"{name.replace(' ', '_')}.pdf", serial, MATS["PF"], name, at, cum, 3)
    return path, cum, at


def test_round_trip_recovers_every_field(tmp_path):
    path, cum, at = make_pdf(tmp_path)
    r = parse_pdf(path)
    assert r.sample_name == "PF B1 14.03.2024"
    assert r.measured_at == at
    assert r.serial == "SIM-MS2K-0522"
    assert r.particle_name == "Haematite"
    assert r.sizes == synth.SIZES
    assert r.cum == cum
    assert r.metrics_source == "recomputed"
    expected = metrics.compute(synth.SIZES, cum, MATS["PF"]["density"])
    for k in ("d10", "d50", "d90", "span", "d43", "d32"):
        assert r.metrics[k] == pytest.approx(getattr(expected, k), rel=1e-3), k
    assert max(r.validation.values()) < 0.001


def test_non_report_pdf_is_rejected(tmp_path):
    doc = pymupdf.open()
    doc.new_page().insert_text((72, 72), "Quarterly canteen menu")
    path = tmp_path / "menu.pdf"
    doc.save(path)
    with pytest.raises(ReportParseError):
        parse_pdf(path)


def test_ingest_stores_moves_and_dedupes(tmp_path):
    inbox = tmp_path / "inbox"
    inbox.mkdir()
    path, _, _ = make_pdf(inbox)
    (inbox / "junk.pdf").write_bytes(b"%PDF-1.4 not really")
    copy = inbox / "again.pdf"
    copy.write_bytes(path.read_bytes())

    store = SqliteStore(tmp_path / "t.db")
    counts = ingest.process(inbox, store, LAB)

    assert counts == {"stored": 1, "duplicate": 1, "failed": 1}
    assert not list(inbox.glob("*.pdf"))
    assert (inbox / "failed" / "junk.pdf.error.txt").exists()
    [run] = store.runs()
    assert run["material"] == "Pellet feed"
    assert store.run(run["id"])["sizes"] == synth.SIZES
