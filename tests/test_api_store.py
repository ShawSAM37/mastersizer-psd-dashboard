import itertools

import mongomock
import pytest
from fastapi.testclient import TestClient

from psd import lab as labcfg, synth
from psd.api import create_app
from psd.store import MongoStore, SqliteStore

LAB = labcfg.load()
SAMPLE = list(itertools.islice(synth.runs(), 120))


def seeded(store):
    for m in LAB["machines"]:
        store.upsert_machine(m["serial"], m["name"], m["location"])
    for r in SAMPLE:
        store.add_run(synth.record(*r))
    return store


@pytest.fixture(params=["sqlite", "mongo"])
def store(request, tmp_path):
    if request.param == "sqlite":
        return seeded(SqliteStore(tmp_path / "t.db"))
    return seeded(MongoStore("mongodb://test", client=mongomock.MongoClient()))


def test_both_stores_agree_on_filters(store):
    serial = "SIM-MS2K-0522"
    rows = store.runs(machine=serial, start="2024-01-05", end="2024-01-20T23:59:59")
    assert rows and all(r["machine_serial"] == serial for r in rows)
    assert all("2024-01-05" <= r["measured_at"] <= "2024-01-20T23:59:59" for r in rows)
    assert [r["measured_at"] for r in rows] == sorted(r["measured_at"] for r in rows)
    assert store.add_run(synth.record(*SAMPLE[0])) is False   # duplicate ignored
    machines = {m["serial"]: m for m in store.machines()}
    assert machines[serial]["name"] == "Mastersizer B"
    assert machines[serial]["runs"] == sum(1 for r in SAMPLE if r[0] == serial)


def test_api_endpoints(tmp_path):
    client = TestClient(create_app(seeded(SqliteStore(tmp_path / "t.db")), LAB))
    assert client.get("/api/health").json()["ok"]
    assert len(client.get("/api/machines").json()) == 3
    runs = client.get("/api/runs", params={"material": "Pellet feed"}).json()
    assert runs and {r["material"] for r in runs} == {"Pellet feed"}

    one = client.get(f"/api/runs/{runs[0]['id']}").json()
    assert len(one["frequency"]) == len(one["sizes"]) - 1
    assert "source_hash" not in one
    assert client.get("/api/runs/nope").status_code == 404

    csv = client.get("/api/runs.csv", params={"material": "Pellet feed"})
    assert csv.headers["content-type"].startswith("text/csv")
    assert len(csv.text.strip().splitlines()) == len(runs) + 1

    assert "Particle Size Insights" in client.get("/").text
