"""Snapshot the store into web/data/demo.json so the dashboard runs with no
backend at all (this is what the GitHub Pages demo serves).

    python -m psd.export_static
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from . import lab as labcfg
from .store import open_store

OUT = Path(__file__).resolve().parent.parent / "web" / "data" / "demo.json"


def main() -> None:
    store, lab = open_store(), labcfg.load()
    runs = []
    sizes = None
    for summary in store.runs():
        full = store.run(summary["id"])
        sizes = sizes or full["sizes"]
        if full["sizes"] != sizes:
            raise SystemExit("runs use different size grids; the static demo expects one")
        # Curves as integer hundredths of a percent: about half the bytes.
        slim = {k: (round(v, 3) if isinstance(v, float) else v) for k, v in summary.items()}
        runs.append({**slim, "cum100": [round(c * 100) for c in full["cum"]]})
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps({
        "generated": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "machines": store.machines(),
        "materials": lab["materials"],
        "sizes": sizes,
        "runs": runs,
    }, separators=(",", ":")), encoding="utf-8")
    print(f"wrote {len(runs)} runs to {OUT} ({OUT.stat().st_size / 1024:.0f} KB)")


if __name__ == "__main__":
    main()
