"""Mastersizer 2000 "Result Analysis Report" PDF -> one normalised record.

The PDF's text order is scrambled (labels and values are emitted in no useful
order), so reading it line by line does not work. Instead every text span is
read with its position and values are found geometrically:

* header fields: the value sits directly UNDER its label, left-aligned;
* d(0.1) / d(0.5) / d(0.9): the value sits to the RIGHT of the label;
* the size table: four column pairs of (Size um, Vol Under %), assigned to a
  column by x-position and to a row by y-position.

Statistics are then recomputed from the table and checked against the
numbers the instrument printed, so a mis-parsed table is caught, not stored.
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import pymupdf

from . import metrics

SIZE_RE = re.compile(r"^\d+\.\d{3}$")   # table sizes print with 3 decimals
VOL_RE = re.compile(r"^\d+\.\d{2}$")    # table volumes print with 2 decimals
NUM_RE = re.compile(r"^-?\d+(\.\d+)?$")
DATE_FMT = "%A, %B %d, %Y %I:%M:%S %p"

# Default densities (g/cm^3) for the SSA figure, keyed by "Particle Name".
DENSITIES = {"haematite": 5.26, "hematite": 5.26, "magnetite": 5.18,
             "limestone": 2.71, "dolomite": 2.85, "coal": 1.35, "quartz": 2.65}

VALIDATION_TOLERANCE = 0.03   # 3 % relative on d10/d50/d90


class ReportParseError(ValueError):
    pass


@dataclass
class Span:
    text: str
    x0: float
    y0: float
    x1: float


@dataclass
class Report:
    sample_name: str
    measured_at: datetime
    serial: str
    particle_name: str
    dispersant: str
    accessory: str
    file_name: str
    instrument: str
    obscuration: float | None
    weighted_residual: float | None
    sizes: list[float]
    cum: list[float]
    reported: dict[str, float]
    metrics: dict[str, float]
    metrics_source: str              # "recomputed" or "reported"
    validation: dict[str, float] = field(default_factory=dict)
    source_hash: str = ""


def _spans(page) -> list[Span]:
    out = []
    for block in page.get_text("dict")["blocks"]:
        for line in block.get("lines", []):
            for s in line["spans"]:
                t = s["text"].strip()
                if t:
                    x0, y0, x1, _ = s["bbox"]
                    out.append(Span(t, x0, y0, x1))
    return out


def _find_label(spans: list[Span], label: str) -> Span | None:
    # Exact match first: "Measured" must not pick up "Measured by:".
    label = label.lower()
    names = [(s, s.text.lower().rstrip(" :")) for s in spans]
    return (next((s for s, n in names if n == label), None)
            or next((s for s, n in names if n.startswith(label)), None))


def _below(spans: list[Span], label: str) -> str | None:
    lab = _find_label(spans, label)
    if lab is None:
        return None
    cands = [s for s in spans
             if abs(s.x0 - lab.x0) < 6 and 3 < s.y0 - lab.y0 < 16 and s is not lab]
    return min(cands, key=lambda s: s.y0).text if cands else None


def _right(spans: list[Span], label: str) -> str | None:
    lab = _find_label(spans, label)
    if lab is None:
        return None
    cands = [s for s in spans
             if abs(s.y0 - lab.y0) < 3 and 0 <= s.x0 - lab.x1 < 120 and NUM_RE.match(s.text)]
    return min(cands, key=lambda s: s.x0).text if cands else None


def _num(text: str | None) -> float | None:
    return float(text) if text and NUM_RE.match(text) else None


def _table(spans: list[Span]) -> tuple[list[float], list[float]]:
    headers = sorted((s for s in spans if s.text.lower().startswith("size (")), key=lambda s: s.x0)
    if not headers:
        raise ReportParseError("no size table found")
    top = min(h.y0 for h in headers)
    edges = [h.x0 - 10 for h in headers] + [float("inf")]
    cells: dict[tuple[int, int], list[Span]] = {}
    for s in spans:
        if s.y0 <= top + 5 or not NUM_RE.match(s.text):
            continue
        col = next((i for i in range(len(headers)) if edges[i] <= s.x0 < edges[i + 1]), None)
        if col is not None:
            cells.setdefault((col, round(s.y0)), []).append(s)
    pairs = []
    for row in cells.values():
        row.sort(key=lambda s: s.x0)
        if len(row) == 2 and SIZE_RE.match(row[0].text) and VOL_RE.match(row[1].text):
            pairs.append((float(row[0].text), float(row[1].text)))
    pairs = sorted(set(pairs))
    if len(pairs) < 10:
        raise ReportParseError(f"size table too short ({len(pairs)} rows readable)")
    sizes, cum = [p[0] for p in pairs], [p[1] for p in pairs]
    if any(b < a - 0.05 for a, b in zip(cum, cum[1:])):
        raise ReportParseError("size table is not cumulative (values decrease)")
    return sizes, cum


def parse_pdf(path: str | Path) -> Report:
    path = Path(path)
    data = path.read_bytes()
    doc = pymupdf.open(stream=data, filetype="pdf")
    spans = [s for page in doc for s in _spans(page)]
    full = "\n".join(page.get_text() for page in doc)

    sample = _below(spans, "Sample Name")
    measured = _below(spans, "Measured")
    if not sample or not measured:
        raise ReportParseError("not a Mastersizer result report (no sample name / measured date)")
    try:
        measured_at = datetime.strptime(measured, DATE_FMT)
    except ValueError as e:
        raise ReportParseError(f"unreadable measurement date {measured!r}") from e

    serial = re.search(r"Serial Number\s*:\s*(\S+)", full)
    instrument = re.search(r"(Mastersizer[^\n]*?Ver\.\s*[\d.]+)", full)
    file_name = re.search(r"File name:\s*([^\n]+)", full)

    reported = {k: v for k, v in {
        "d10": _num(_right(spans, "d(0.1)")),
        "d50": _num(_right(spans, "d(0.5)")),
        "d90": _num(_right(spans, "d(0.9)")),
        "span": _num(_below(spans, "Span")),
        "d43": _num(_below(spans, "Vol. Weighted Mean")),
        "d32": _num(_below(spans, "Surface Weighted Mean")),
        "uniformity": _num(_below(spans, "Uniformity")),
        "ssa": _num(_below(spans, "Specific Surface Area")),
    }.items() if v is not None}

    sizes, cum = _table(spans)
    particle = _below(spans, "Particle Name") or "unknown"
    computed = metrics.compute(sizes, cum, DENSITIES.get(particle.lower(), 1.0)).as_dict()

    validation = {k: abs(computed[k] - reported[k]) / reported[k]
                  for k in ("d10", "d50", "d90") if reported.get(k)}
    trusted = validation and max(validation.values()) <= VALIDATION_TOLERANCE
    if trusted:
        # SSA depends on the density entered on the instrument: keep its figure.
        chosen, source = {**computed, **{k: reported[k] for k in ("ssa",) if k in reported}}, "recomputed"
    elif {"d10", "d50", "d90"} <= reported.keys():
        # Table only partly readable: fall back to the instrument's own numbers.
        chosen, source = {**computed, **reported}, "reported"
    else:
        raise ReportParseError("table statistics disagree with the report and no fallback values printed")

    return Report(
        sample_name=sample,
        measured_at=measured_at,
        serial=serial.group(1) if serial else "unknown",
        particle_name=particle,
        dispersant=_below(spans, "Dispersant Name") or "",
        accessory=_below(spans, "Accessory Name") or "",
        file_name=file_name.group(1).strip() if file_name else path.name,
        instrument=instrument.group(1) if instrument else "Mastersizer",
        obscuration=_num(_below(spans, "Obscuration")),
        weighted_residual=_num(_below(spans, "Weighted Residual")),
        sizes=sizes,
        cum=cum,
        reported=reported,
        metrics=chosen,
        metrics_source=source,
        validation={k: round(v, 5) for k, v in validation.items()},
        source_hash=hashlib.sha256(data).hexdigest(),
    )
