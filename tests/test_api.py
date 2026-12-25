from fastapi.testclient import TestClient

from flowcost import anomalies, api, backtest, estimate, forecast, report, savings


def test_api(cfg, monkeypatch):
    for mod in (backtest, forecast, estimate, anomalies, savings, report):  # forecast reads the backtest band
        mod.run(cfg)
    api.cfg.cache_clear()
    api._estimator.cache_clear()
    monkeypatch.setattr(api, "cfg", lambda: cfg)
    c = TestClient(api.app)
    assert c.get("/health").json() == {"ok": True}
    assert len(c.get("/sites").json()) >= 5
    f = c.get("/forecast/apt-01").json()
    assert f["rows"][0]["lo"] <= f["rows"][0]["yhat"] <= f["rows"][0]["hi"]
    assert c.get("/forecast/apt-01", params={"by": "env_team"}).status_code == 200
    assert c.get("/forecast/nope-99").status_code == 404
    assert c.get("/forecast/x;drop").status_code == 400
    e = c.post(
        "/sites/estimate", json={"kind": "airport", "sensors": 150, "yearly_people": 11e6, "go_live": "2026-09-07"}
    ).json()
    assert len(e["months"]) == 12 and e["months"][0]["p10"] <= e["months"][0]["p90"]
    assert (
        c.post("/sites/estimate", json={"kind": "port", "sensors": 1, "yearly_people": 1, "go_live": "x"}).status_code == 422
    )
    assert "incidents" in c.get("/anomalies").json()
    assert c.get("/unit-cost", params={"site": "apt-01"}).json()["rows"]
    assert c.get("/savings").json()["monthly_saving_total"] > 0
    assert "coverage_last_month" in c.get("/tag-coverage").json()
