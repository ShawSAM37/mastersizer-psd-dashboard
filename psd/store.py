"""Where normalised runs live. SQLite by default; MongoDB when MONGO_URI is set.

Both stores take and return the same plain dicts, so the API and the ingest
worker never know which one is behind them.
"""
from __future__ import annotations

import json
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

METRIC_KEYS = ("d10", "d50", "d90", "span", "d43", "d32", "uniformity", "ssa")
SUMMARY_KEYS = ("id", "machine_serial", "sample_name", "material", "particle_name",
                "measured_at", "file_name", "obscuration", "weighted_residual",
                "metrics_source") + METRIC_KEYS


def record_from_report(report, material: str) -> dict:
    """Flatten a parser.Report into the stored shape."""
    return {
        "id": report.source_hash[:12],
        "source_hash": report.source_hash,
        "machine_serial": report.serial,
        "sample_name": report.sample_name,
        "material": material,
        "particle_name": report.particle_name,
        "measured_at": report.measured_at.isoformat(timespec="seconds"),
        "file_name": report.file_name,
        "instrument": report.instrument,
        "obscuration": report.obscuration,
        "weighted_residual": report.weighted_residual,
        "metrics_source": report.metrics_source,
        **{k: report.metrics[k] for k in METRIC_KEYS},
        "sizes": report.sizes,
        "cum": report.cum,
    }


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class SqliteStore:
    def __init__(self, path: str | Path):
        self.db = sqlite3.connect(str(path), check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(f"""
            CREATE TABLE IF NOT EXISTS machines (
                serial TEXT PRIMARY KEY, name TEXT, location TEXT);
            CREATE TABLE IF NOT EXISTS runs (
                source_hash TEXT PRIMARY KEY, id TEXT UNIQUE, machine_serial TEXT,
                sample_name TEXT, material TEXT, particle_name TEXT, measured_at TEXT,
                file_name TEXT, instrument TEXT, obscuration REAL, weighted_residual REAL,
                metrics_source TEXT, {", ".join(f"{k} REAL" for k in METRIC_KEYS)},
                sizes TEXT, cum TEXT, ingested_at TEXT);
            CREATE INDEX IF NOT EXISTS runs_by_machine_time ON runs (machine_serial, measured_at);
        """)

    def upsert_machine(self, serial: str, name: str, location: str = "") -> None:
        self.db.execute("INSERT INTO machines VALUES (?,?,?) ON CONFLICT(serial) DO UPDATE "
                        "SET name=excluded.name, location=excluded.location", (serial, name, location))
        self.db.commit()

    def add_run(self, rec: dict) -> bool:
        """Insert one run; False if this exact report was stored before."""
        self.db.execute("INSERT OR IGNORE INTO machines VALUES (?,?,?)",
                        (rec["machine_serial"], rec["machine_serial"], ""))
        row = {**rec, "sizes": json.dumps(rec["sizes"]), "cum": json.dumps(rec["cum"]),
               "ingested_at": _now()}
        cols = ", ".join(row)
        cur = self.db.execute(f"INSERT OR IGNORE INTO runs ({cols}) VALUES ({', '.join('?' * len(row))})",
                              tuple(row.values()))
        self.db.commit()
        return cur.rowcount == 1

    def machines(self) -> list[dict]:
        rows = self.db.execute("""
            SELECT m.serial, m.name, m.location, COUNT(r.id) AS runs,
                   MIN(r.measured_at) AS first, MAX(r.measured_at) AS last
            FROM machines m LEFT JOIN runs r ON r.machine_serial = m.serial
            GROUP BY m.serial ORDER BY m.name""").fetchall()
        return [dict(r) for r in rows]

    def runs(self, machine=None, material=None, start=None, end=None) -> list[dict]:
        where, args = [], []
        for col, op, val in (("machine_serial", "=", machine), ("material", "=", material),
                             ("measured_at", ">=", start), ("measured_at", "<=", end)):
            if val:
                where.append(f"{col} {op} ?")
                args.append(val)
        sql = f"SELECT {', '.join(SUMMARY_KEYS)} FROM runs"
        if where:
            sql += " WHERE " + " AND ".join(where)
        return [dict(r) for r in self.db.execute(sql + " ORDER BY measured_at", args)]

    def run(self, run_id: str) -> dict | None:
        r = self.db.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
        if r is None:
            return None
        d = dict(r)
        d["sizes"], d["cum"] = json.loads(d["sizes"]), json.loads(d["cum"])
        return d

    def last_ingested(self) -> str | None:
        return self.db.execute("SELECT MAX(ingested_at) FROM runs").fetchone()[0]


class MongoStore:
    def __init__(self, uri: str, db: str = "psd", client=None):
        if client is None:
            import pymongo
            client = pymongo.MongoClient(uri)
        self.m = client[db]["machines"]
        self.r = client[db]["runs"]
        self.r.create_index([("machine_serial", 1), ("measured_at", 1)])
        self.r.create_index("id", unique=True)

    def upsert_machine(self, serial: str, name: str, location: str = "") -> None:
        self.m.update_one({"_id": serial}, {"$set": {"name": name, "location": location}}, upsert=True)

    def add_run(self, rec: dict) -> bool:
        self.m.update_one({"_id": rec["machine_serial"]},
                          {"$setOnInsert": {"name": rec["machine_serial"], "location": ""}}, upsert=True)
        res = self.r.update_one({"_id": rec["source_hash"]},
                                {"$setOnInsert": {**rec, "ingested_at": _now()}}, upsert=True)
        return res.upserted_id is not None

    def machines(self) -> list[dict]:
        out = []
        for m in self.m.find():
            times = [r["measured_at"] for r in self.r.find({"machine_serial": m["_id"]}, {"measured_at": 1})]
            out.append({"serial": m["_id"], "name": m["name"], "location": m.get("location", ""),
                        "runs": len(times), "first": min(times, default=None), "last": max(times, default=None)})
        return sorted(out, key=lambda m: m["name"])

    def runs(self, machine=None, material=None, start=None, end=None) -> list[dict]:
        q: dict = {}
        if machine:
            q["machine_serial"] = machine
        if material:
            q["material"] = material
        if start or end:
            q["measured_at"] = {**({"$gte": start} if start else {}), **({"$lte": end} if end else {})}
        proj = {k: 1 for k in SUMMARY_KEYS} | {"_id": 0}
        return list(self.r.find(q, proj).sort("measured_at", 1))

    def run(self, run_id: str) -> dict | None:
        return self.r.find_one({"id": run_id}, {"_id": 0})

    def last_ingested(self) -> str | None:
        doc = self.r.find_one(sort=[("ingested_at", -1)])
        return doc["ingested_at"] if doc else None


def open_store():
    """MONGO_URI wins if set; otherwise SQLite at PSD_DB (default psd.db)."""
    uri = os.environ.get("MONGO_URI")
    if uri:
        return MongoStore(uri)
    return SqliteStore(os.environ.get("PSD_DB", "psd.db"))
