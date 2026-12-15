"""Lab configuration: which instruments exist and what each material should measure."""
from __future__ import annotations

import json
import os
from pathlib import Path

DEFAULT = Path(__file__).resolve().parent.parent / "lab.json"


def load(path: str | Path | None = None) -> dict:
    return json.loads(Path(path or os.environ.get("PSD_LAB", DEFAULT)).read_text(encoding="utf-8"))


def material_for(sample_name: str, particle_name: str, lab: dict) -> str:
    """Sample names start with a material code ("PF B2 14.03.2024");
    fall back to the instrument's particle name when the code is unknown."""
    code = sample_name.split()[0].upper() if sample_name.split() else ""
    for m in lab["materials"]:
        if m["code"] == code:
            return m["name"]
    return particle_name
