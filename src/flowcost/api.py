"""FastAPI service over the warehouse and the reports. Read-only."""

from __future__ import annotations

import json
from functools import lru_cache

import pandas as pd
from fastapi import FastAPI, HTTPException, Query
from pydantic import BaseModel, Field

from . import config, estimate, warehouse

app = FastAPI(
    title="FlowCost",
    version="0.1.0",
    description="Driver-based AWS cost forecasts, new-site estimates, unit cost, anomalies and savings per site.",
)


@lru_cache(maxsize=1)
def cfg():
    return config.load()


def _report(name: str) -> dict:
    p = cfg().reports / f"{name}.json"
    if not p.exists():
        raise HTTPException(503, f"{p.name} missing: run `flowcost run` first")
    return json.loads(p.read_text())


def _records(df: pd.DataFrame) -> list[dict]:
    return json.loads(df.to_json(orient="records", date_format="iso"))


@lru_cache(maxsize=1)
def _estimator():
    c = cfg()
    df = estimate.frame(c)
    qs = c["estimate"]["quantiles"]
    return estimate.fit(df, qs), estimate.residuals(df, qs)


class NewSite(BaseModel):
    kind: str = Field(pattern="^(airport|station)$")
    sensors: int = Field(gt=0, le=5000)
    yearly_people: float = Field(gt=0)
    go_live: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    months: int = Field(12, ge=1, le=36)


@app.get("/health")
def health():
    return {"ok": cfg().warehouse.exists()}


@app.get("/sites")
def sites():
    return _records(warehouse.read(cfg(), "select * from silver.stg_sites order by site"))


@app.get("/forecast/{site}")
def forecast(site: str, by: str = Query("site", pattern="^(site|env_team)$")):
    if by == "site":
        df = warehouse.read(
            cfg(), f"select day, yhat, lo, hi from ml.forecast_daily where site = '{_safe(site)}' order by day"
        )
    else:
        df = warehouse.read(
            cfg(),
            f"select day, environment, team, yhat from ml.forecast_env_team where site = '{_safe(site)}' order by day, 2, 3",
        )
    if df.empty:
        raise HTTPException(404, f"no forecast for {site}")
    return {"site": site, "currency": "USD", "rows": _records(df)}


@app.get("/forecast/{site}/monthly")
def forecast_monthly(site: str):
    df = warehouse.read(
        cfg(), f"select month, cost, days from ml.forecast_monthly where site = '{_safe(site)}' order by month"
    )
    if df.empty:
        raise HTTPException(404, f"no forecast for {site}")
    return {"site": site, "currency": "USD", "rows": _records(df)}


@app.post("/sites/estimate")
def new_site(body: NewSite):
    fits, cal = _estimator()
    rows = estimate.estimate(
        cfg(),
        fits,
        cal,
        kind=body.kind,
        sensors=body.sensors,
        yearly_people=body.yearly_people,
        go_live=body.go_live,
        months=body.months,
    )
    v = _report("new_site_estimate")["validation"]
    return {
        "currency": "USD",
        "months": rows,
        "validation": {k: v[k] for k in ("p10_p90_coverage", "p50_mape", "site_months", "sites")},
    }


@app.get("/unit-cost")
def unit_cost(site: str | None = None):
    r = _report("unit_cost")
    rows = [x for x in r["monthly"] if site is None or x["site"] == site]
    return {"unit": "USD per 1,000 people tracked", "rows": rows}


@app.get("/anomalies")
def anomalies():
    r = _report("anomalies")
    return {"detector": r["detectors"]["driver"], "incidents": r["incidents_driver"]}


@app.get("/savings")
def savings():
    return _report("savings")


@app.get("/tag-coverage")
def tag_coverage():
    return _report("tag_coverage")


@app.get("/growth")
def growth():
    return _report("growth")


def _safe(s: str) -> str:
    if not s.replace("-", "").isalnum():
        raise HTTPException(400, "bad site id")
    return s
