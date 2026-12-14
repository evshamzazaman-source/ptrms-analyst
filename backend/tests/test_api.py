from fastapi.testclient import TestClient

from ptrms.api import app

client = TestClient(app)


def test_full_flow(export_bytes, peaklist_bytes, logsheet_bytes):
    sid = client.post("/api/sessions").json()["session"]
    r = client.post(f"/api/sessions/{sid}/measurement", files={"file": ("e.txt", export_bytes)}, data={"instrument": "ionicon"})
    assert r.status_code == 200, r.text
    assert r.json()["ions"] == 3
    assert client.post(f"/api/sessions/{sid}/peaklist", files={"file": ("p.xlsx", peaklist_bytes)}).status_code == 200
    assert client.post(f"/api/sessions/{sid}/logsheet", files={"file": ("l.xlsx", logsheet_bytes)}).json()["phases"] == 4
    assert client.post(f"/api/sessions/{sid}/match", json={"tolerance": 0.005}).json()["matched"] == 3
    r = client.post(f"/api/sessions/{sid}/process", json={"interval": "10s", "trim_start_s": 60})
    assert r.json()["samples"] == 4
    r = client.post(
        f"/api/sessions/{sid}/corrections",
        json={"chain": [{"type": "moisture", "value": 5}, {"type": "oxygen", "value": 15, "reference": "13 %"}]},
    )
    assert r.status_code == 200, r.text
    r = client.post(f"/api/sessions/{sid}/stats", json={"test": "pca", "n_components": 2})
    assert r.status_code == 200, r.text
    assert len(r.json()["scores"]) == 4
    r = client.post(f"/api/sessions/{sid}/stats", json={"test": "anova1", "factor": "phase", "prep": {"transform": "none", "scaling": "none"}})
    assert r.status_code == 200, r.text
    ts = client.get(f"/api/sessions/{sid}/timeseries", params={"ions": "m59.049 (m59_Peak0) (Conc)"}).json()
    assert ts["series"][0]["label"] == "m59.049 Acetone" and len(ts["phases"]) == 4
    csv = client.get(f"/api/sessions/{sid}/export/samples.csv").text
    assert "O2 ref 13 %" in csv.splitlines()[0]


def test_planned_instrument_gives_clear_error(export_bytes):
    sid = client.post("/api/sessions").json()["session"]
    r = client.post(f"/api/sessions/{sid}/measurement", files={"file": ("e.txt", export_bytes)}, data={"instrument": "tofwerk"})
    assert r.status_code == 422 and "not available yet" in r.json()["detail"]
