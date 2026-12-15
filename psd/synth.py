"""Synthetic lab: realistic Mastersizer runs and look-alike report PDFs.

Plant data can't be published, so the demo runs on a simulated lab: three
instruments, four materials, six months of shifts, with the kind of stories
real data has -- a grinding mill slowly coarsening until its media is topped
up, a coal-source change, and a day of bad dispersion.

    python -m psd.synth seed            # fill the store with six months of runs
    python -m psd.synth pdfs inbox/ 5   # write 5 report PDFs for the ingest worker
"""
from __future__ import annotations

import argparse
import hashlib
import math
import random
from datetime import date, datetime, timedelta
from pathlib import Path

from . import lab as labcfg
from . import metrics
from .store import METRIC_KEYS, open_store

# Report size classes (um), 80 rows = 4 columns x 20 rows on one page.
SIZES = [0.02, 0.03, 0.05, 0.07, 0.1, 0.15, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9,
         1.0, 1.2, 1.4, 1.5, 1.7, 2.0, 2.5, 3.0, 3.5, 4.0, 4.5, 5.0, 6.0, 7.0, 8.0, 9.0,
         10, 11, 12, 13, 14, 15, 16, 18, 20, 22, 25, 28, 32, 36, 40, 45, 50, 56, 63, 71,
         80, 90, 100, 112, 125, 140, 160, 180, 200, 224, 250, 280, 315, 355, 400, 450,
         500, 560, 630, 710, 800, 900, 1000, 1120, 1250, 1400, 1600, 1800, 1900, 2000]

# Which instrument measures which materials, and typical median (um).
SCHEDULE = {"SIM-MS2K-0417": [("GC", 24.0), ("LS", 46.0)],
            "SIM-MS2K-0522": [("PF", 29.0)],
            "SIM-MS2K-0631": [("PCI", 58.0), ("LS", 48.0)]}
START, END = date(2024, 1, 2), date(2024, 6, 26)


def _phi(x: float) -> float:
    return 0.5 * (1 + math.erf(x / math.sqrt(2)))


def curve(median: float, sigma: float, fines: float, coarse: float) -> list[float]:
    """Cumulative volume-undersize (%) for a three-mode log-normal mixture."""
    modes = [(1 - fines - coarse, median, sigma),
             (fines, median / 9, 0.7),
             (coarse, median * 4.5, 0.45)]
    cum = [100 * sum(w * _phi((math.log(s) - math.log(m)) / sg) for w, m, sg in modes) for s in SIZES]
    return [round(c, 2) for c in cum]


def _median_on(serial: str, code: str, base: float, day: date, rng: random.Random) -> float:
    t = (day - START).days
    m = base
    if serial == "SIM-MS2K-0522":          # mill media wear: coarsens, then top-up on day 140
        m *= 1 + 0.0055 * max(0, (t % 140) - 70) if t < 140 else 1 + 0.0004 * (t - 140)
    if serial == "SIM-MS2K-0631" and code == "PCI" and day >= date(2024, 5, 13):
        m *= 1.18                           # new coal source: a step change
    return m * rng.lognormvariate(0, 0.045)


def runs(seed: int = 7):
    """Yield (serial, material dict, sample name, measured_at, cum) for the whole period."""
    rng = random.Random(seed)
    lab = labcfg.load()
    mats = {m["code"]: m for m in lab["materials"]}
    day = START
    while day <= END:
        if day.weekday() != 6:              # the lab doesn't run on Sundays
            for serial, plan in SCHEDULE.items():
                for code, base in plan:
                    for shift in range(rng.choice((1, 2, 2))):
                        at = datetime.combine(day, datetime.min.time()) + timedelta(
                            hours=8 + 5 * shift + rng.random() * 4, seconds=rng.randrange(60))
                        sigma = 0.62 + rng.uniform(-0.04, 0.04)
                        fines = 0.04 + rng.uniform(0, 0.03)
                        coarse = 0.02 + rng.uniform(0, 0.02)
                        if serial == "SIM-MS2K-0417" and day == date(2024, 3, 19):
                            fines += 0.30           # poor dispersion: agglomerates read as fines
                        median = _median_on(serial, code, base, day, rng)
                        name = f"{code} B{shift + 1} {day:%d.%m.%Y}"
                        yield serial, mats[code], name, at.replace(microsecond=0), curve(median, sigma, fines, coarse)
        day += timedelta(days=1)


def record(serial: str, mat: dict, name: str, at: datetime, cum: list[float], rng=None) -> dict:
    """The stored shape for a synthetic run (same as a parsed PDF would give)."""
    rng = rng or random.Random(f"{serial}|{name}|{at}")
    m = metrics.compute(SIZES, cum, mat["density"]).as_dict()
    h = hashlib.sha256(f"{serial}|{name}|{at.isoformat()}".encode()).hexdigest()
    return {"id": h[:12], "source_hash": h, "machine_serial": serial, "sample_name": name,
            "material": mat["name"], "particle_name": mat["particle"],
            "measured_at": at.isoformat(timespec="seconds"),
            "file_name": f"{name.replace(' ', '_')}.mea", "instrument": "Mastersizer 2000 (simulated)",
            "obscuration": round(rng.uniform(10, 20), 2), "weighted_residual": round(rng.uniform(0.3, 0.9), 3),
            "metrics_source": "recomputed", **{k: m[k] for k in METRIC_KEYS},
            "sizes": SIZES, "cum": cum}


# ---------------------------------------------------------------- PDF writer
def write_pdf(path: str | Path, serial: str, mat: dict, name: str, at: datetime,
              cum: list[float], record_no: int = 1) -> Path:
    """A report laid out like the instrument's own: labels above values,
    d-values inline, 4-column size table. Clearly watermarked as synthetic."""
    from reportlab.lib.colors import Color, black, red
    from reportlab.lib.pagesizes import letter
    from reportlab.pdfgen import canvas

    m = metrics.compute(SIZES, cum, mat["density"])
    path = Path(path)
    c = canvas.Canvas(str(path), pagesize=letter)
    H = letter[1]

    def text(x, y, s, size=7.5, bold=False, color=black):
        c.setFillColor(color)
        c.setFont("Helvetica-Bold" if bold else "Helvetica", size)
        c.drawString(x, H - y - size, s)

    def field_(x, y, label, value):
        text(x, y, label, bold=True)
        text(x, y + 9.8, value)

    stamp = f"{at:%A, %B} {at.day}, {at.year} {int(at.strftime('%I'))}:{at:%M:%S %p}"
    text(234, 40, "Result Analysis Report", 14, bold=True)
    text(150, 22, "SYNTHETIC DEMO REPORT - generated by psd.synth, not instrument output", 8, True, red)
    field_(33.8, 76.3, "Sample Name:", name)
    field_(195.1, 76.3, "SOP Name:", "")
    field_(361.4, 76.3, "Measured:", stamp)
    field_(33.8, 99.1, "Sample Source & type:", "Demo Plant")
    field_(195.1, 99.1, "Measured by:", "lab")
    field_(361.4, 99.1, "Analysed:", stamp)
    field_(33.8, 120.9, "Sample bulk lot ref:", str(100000 + record_no))
    field_(195.1, 120.9, "Result Source:", "Averaged")
    field_(33.8, 153.6, "Particle Name:", mat["particle"])
    field_(195.1, 153.6, "Accessory Name:", "Hydro 2000MU (A)")
    field_(361.4, 153.6, "Analysis model:", "General purpose")
    field_(498.0, 175.4, "Obscuration:", f"{12 + record_no % 7:.2f}")
    field_(33.8, 196.3, "Dispersant Name:", "Water")
    field_(361.4, 196.3, "Weighted Residual:", f"{0.4 + (record_no % 5) / 10:.3f}")
    field_(33.8, 226.8, "Concentration:", "0.0150")
    field_(195.1, 226.8, "Span :", f"{m.span:.3f}")
    field_(361.4, 226.8, "Uniformity:", f"{m.uniformity:.3g}")
    field_(33.8, 252.0, "Specific Surface Area:", f"{m.ssa:.3f}")
    field_(195.1, 252.0, "Surface Weighted Mean D[3,2]:", f"{m.d32:.3f}")
    field_(361.4, 252.0, "Vol. Weighted Mean D[4,3]:", f"{m.d43:.3f}")
    for x, label, v in ((41.3, "d(0.1):", m.d10), (254.2, "d(0.5):", m.d50), (468.0, "d(0.9):", m.d90)):
        text(x, 289.4, label, bold=True, color=Color(0.55, 0, 0))
        text(x + 41, 289.4, f"{v:.3f}", color=Color(0.55, 0, 0))
        text(x + 87, 289.4, "um", color=Color(0.55, 0, 0))

    # Distribution plot (frequency per log-class), 100..480 x 315..450 top-coords.
    freq = metrics.frequency(SIZES, cum)
    x0, x1, yt, yb = 100, 480, 315, 450
    top = max(f for _, f in freq) * 1.15 or 1
    lx = lambda s: x0 + (math.log10(s) - math.log10(0.01)) / (math.log10(2000) - math.log10(0.01)) * (x1 - x0)
    c.setStrokeColor(black)
    c.rect(x0, H - yb, x1 - x0, yb - yt)
    c.setStrokeColor(red)
    pts = [(lx(s), H - (yb - f / top * (yb - yt))) for s, f in freq]
    for (ax, ay), (bx, by) in zip(pts, pts[1:]):
        c.line(ax, ay, bx, by)
    text(250, 300, "Particle Size Distribution", 8, bold=True)

    # Size table: 4 column pairs x 20 rows.
    for col in range(4):
        cx = 67.4 + col * 131.5
        text(cx, 512, "Size (um)   Vol Under %", 7, bold=True)
        for row in range(20):
            i = col * 20 + row
            y = 525 + row * 11
            size_s, vol_s = f"{SIZES[i]:.3f}", f"{cum[i]:.2f}"
            c.setFont("Helvetica", 7)
            c.setFillColor(black)
            c.drawRightString(cx + 45, H - y - 7, size_s)
            c.drawRightString(cx + 100, H - y - 7, vol_s)

    text(28.3, 750, "Demo Plant Laboratory (simulated)", 6.5)
    text(266.6, 750, "Mastersizer 2000 E Ver. 5.60", 6.5)
    text(266.6, 759, f"Serial Number : {serial}", 6.5)
    text(496.1, 750, f"File name: {name.replace(' ', '_')}.mea", 6.5)
    text(496.1, 759, f"Record Number: {record_no}", 6.5)
    c.showPage()
    c.save()
    return path


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("seed", help="fill the store with six months of synthetic runs")
    p = sub.add_parser("pdfs", help="write synthetic report PDFs (for the ingest worker)")
    p.add_argument("out", type=Path)
    p.add_argument("count", type=int, nargs="?", default=5)
    a = ap.parse_args(argv)

    lab = labcfg.load()
    if a.cmd == "seed":
        store = open_store()
        for mc in lab["machines"]:
            store.upsert_machine(mc["serial"], mc["name"], mc["location"])
        added = sum(store.add_run(record(*r)) for r in runs())
        print(f"seeded {added} runs")
    else:
        a.out.mkdir(parents=True, exist_ok=True)
        mats = {m["code"]: m for m in lab["materials"]}
        rng = random.Random()
        now = datetime.now().replace(microsecond=0)
        for i in range(a.count):
            serial = rng.choice(list(SCHEDULE))
            code, base = rng.choice(SCHEDULE[serial])
            at = now - timedelta(minutes=10 * (a.count - i))
            name = f"{code} B{i % 3 + 1} {at:%d.%m.%Y} R{rng.randrange(1000)}"
            cum = curve(base * rng.lognormvariate(0, 0.05), 0.62, 0.05, 0.03)
            out = write_pdf(a.out / f"{name.replace(' ', '_')}.pdf", serial, mats[code], name, at, cum, i + 1)
            print(out)


if __name__ == "__main__":
    main()
