import json

from flowcost import anomalies, backtest, estimate, forecast, report, savings


def test_backtest_writes_results(cfg):
    out = backtest.run(cfg)
    assert {r["model"] for r in out["results"]} == set(cfg["backtest"]["models"])
    assert (cfg.reports / "backtest.json").exists()
    assert any(r["footfall"] == "actual" for r in out["results"])


def test_forecast_and_growth(cfg):
    out = forecast.run(cfg)
    assert len(out["months"]) == 12
    g = out["growth"]
    assert g["sites"][-1] > 1  # apt-07, stn-07 and apt-08 go live within 12 months of 2025-10
    assert all(a <= b for a, b in zip(g["sites"], g["sites"][1:], strict=False))


def test_estimate_band_is_ordered_and_scored(cfg):
    out = estimate.run(cfg)
    v = out["validation"]
    assert 0 <= v["p10_p90_coverage"] <= 1 and v["site_months"] > 0
    for m in out["planned_sites"]["apt-07"]["months"]:
        assert m["p10"] <= m["p50"] <= m["p90"]


def test_detector_finds_injected_incidents_and_explains_them(cfg):
    out = anomalies.run(cfg)
    d = out["detectors"]["driver"]
    assert d["recall"] >= 0.75 and d["precision"] >= 0.75
    by_id = {i["matches"]: i for i in out["incidents_driver"] if i["matches"]}
    if "gpu-left-running" in by_id:
        assert by_id["gpu-left-running"]["usage_type"] == "EUW3-BoxUsage:g4dn.xlarge"
    if "api-polling" in by_id:
        assert by_id["api-polling"]["service"] == "AWSDataTransfer"


def test_savings_and_reports(cfg):
    s = savings.run(cfg)
    kinds = {i["kind"] for i in s["items"]}
    assert {"idle", "right-size", "s3_lifecycle", "savings_plan"} <= kinds
    lifecycle = [i for i in s["items"] if i["kind"] == "s3_lifecycle"]
    assert {i["site"] for i in lifecycle} == {"apt-03"}  # the only test site without a lifecycle rule
    report.run(cfg)
    assert json.loads((cfg.reports / "service_per_site.json").read_text())["AmazonS3"]["median_monthly_per_site"] > 0
