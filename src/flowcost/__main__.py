"""flowcost CLI. `flowcost run` is the whole pipeline; every step can also run alone."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

from . import config as config_mod

STEPS = ["generate", "ingest", "build", "backtest", "forecast", "estimate", "detect", "savings", "report"]


def dbt_build(cfg) -> dict:
    exe = Path(sys.executable).parent / "dbt"
    project = config_mod.ROOT / "dbt"
    cmd = [
        str(exe),
        "build",
        "--project-dir",
        str(project),
        "--profiles-dir",
        str(project),
        "--target-path",
        str(cfg.data / "dbt_target"),
        "--log-path",
        str(cfg.data / "dbt_logs"),
    ]
    p = subprocess.run(cmd, env=cfg.env(), capture_output=True, text=True)
    tail = [line for line in p.stdout.splitlines() if "Done." in line or "ERROR" in line or "FAIL" in line]
    if p.returncode != 0:
        sys.stdout.write(p.stdout[-4000:])
        raise SystemExit(f"dbt build failed ({p.returncode})")
    return {"dbt": tail[-1].split("Done.")[-1].strip() if tail else "ok"}


def step(cfg, name: str) -> dict:
    if name == "generate":
        from . import generate

        return generate.run(cfg)
    if name == "ingest":
        from . import ingest

        return ingest.run(cfg)
    if name == "build":
        return dbt_build(cfg)
    if name == "backtest":
        from . import backtest

        r = backtest.run(cfg)
        return {"best_model": r["best_model"], "results": r["results"][:3]}
    if name == "forecast":
        from . import forecast

        r = forecast.run(cfg)
        return {"model": r["model"], "cost_growth_12m": r["growth"]["cost"][-1]}
    if name == "estimate":
        from . import estimate

        r = estimate.run(cfg)
        v = r["validation"]
        return {k: v[k] for k in ("p10_p90_coverage", "p50_mape", "baseline_per_sensor_mape")}
    if name == "detect":
        from . import anomalies

        return anomalies.run(cfg)["detectors"]
    if name == "savings":
        from . import savings

        r = savings.run(cfg)
        return {"monthly_saving_total": r["monthly_saving_total"], "by_kind": r["by_kind"]}
    if name == "report":
        from . import report

        return report.run(cfg)
    raise SystemExit(f"unknown step {name}")


def run(cfg, steps) -> dict:
    timings = {}
    for s in steps:
        t0 = time.perf_counter()
        out = step(cfg, s)
        timings[s] = round(time.perf_counter() - t0, 1)
        print(f"[{s}] {timings[s]}s {json.dumps(out, default=str)[:400]}", flush=True)
    if cfg["source"]["kind"] == "generated" or len(steps) == len(STEPS):
        (cfg.reports / "run.json").write_text(json.dumps({"config": cfg.path.name, "seconds": timings}, indent=2))
    return timings


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="flowcost", description=__doc__)
    ap.add_argument("--config", help="config file (default: config.toml or $FLOWCOST_CONFIG)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("run", help="the whole pipeline: " + ", ".join(STEPS))
    for s in STEPS:
        sub.add_parser(s)
    pr = sub.add_parser("pr-cost", help="price a `tofu show -json` plan and project it over 12 months")
    pr.add_argument("plan")
    pr.add_argument("--base", help="plan of the base branch (offline plans have no state)")
    pr.add_argument("--markdown")
    pr.add_argument("--json")
    est = sub.add_parser("estimate-site", help="P10/P50/P90 monthly cost of a site before deployment")
    est.add_argument("--kind", choices=["airport", "station"], required=True)
    est.add_argument("--sensors", type=int, required=True)
    est.add_argument("--yearly-people", type=float, required=True)
    est.add_argument("--go-live", required=True)
    srv = sub.add_parser("serve", help="FastAPI on :8000")
    srv.add_argument("--port", type=int, default=8000)
    a = ap.parse_args(argv)
    cfg = config_mod.load(a.config)
    if a.cmd == "run":
        run(cfg, STEPS)
    elif a.cmd in STEPS:
        run(cfg, [a.cmd])
    elif a.cmd == "pr-cost":
        from . import prcost

        return prcost.run(cfg, a.plan, a.markdown, a.json, a.base)
    elif a.cmd == "estimate-site":
        from . import estimate

        df = estimate.frame(cfg)
        qs = cfg["estimate"]["quantiles"]
        rows = estimate.estimate(
            cfg,
            estimate.fit(df, qs),
            estimate.residuals(df, qs),
            kind=a.kind,
            sensors=a.sensors,
            yearly_people=a.yearly_people,
            go_live=a.go_live,
        )
        print(json.dumps(rows, indent=2))
    elif a.cmd == "serve":
        import uvicorn

        uvicorn.run("flowcost.api:app", host="0.0.0.0", port=a.port)
    return 0


if __name__ == "__main__":
    sys.exit(main())
