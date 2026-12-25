"""Forward forecast per site (daily, 90 days; monthly, 12 months) and the 12-month growth factors.

The model is the global driver model ([forecast] model, linear_drivers by default). It has no
site id, so it also forecasts the signed sites of the plan from their sensors and footfall.
Future drivers come from drivers.build(actual=False): the schedule-implied footfall and the
sensor plan. Environment and team forecasts split each site's forecast by its last 28 days.

Growth factors (reports/growth.json), for month m = 1..12 after the last month of history:
    growth[driver][m] = (daily mean of the driver in month m) / (daily mean in the last month)
with driver one of sites (live sites), sensors, people (planned footfall) or cost (forecast
cost of all sites). The last month is computed the same way (planned drivers, model cost), so
the ratio compares like with like. The PR cost check multiplies a change's monthly cost by it.
"""

from __future__ import annotations

import json

import numpy as np
import pandas as pd

from . import drivers, models, warehouse


def _future(cfg, hist: pd.DataFrame, start: pd.Timestamp, end: pd.Timestamp) -> pd.DataFrame:
    fut = drivers.build(cfg, start.date(), end.date(), actual=False)
    fut["day"] = pd.to_datetime(fut["day"])
    fut = fut[fut["sensors"] > 0].copy()
    lc = {s["id"]: bool(s.get("lifecycle", True)) for s in drivers.all_sites(cfg)}
    fut["lifecycle"] = fut["site"].map(lc)
    fut["people"] = fut["scheduled_people"]
    return fut


def band(cfg, model: str) -> float:
    """90th percentile of the 28-day total error of `model` in the backtest (planned footfall)."""
    p = cfg.reports / "backtest_by_site.csv"
    if not p.exists():
        return float("nan")
    d = pd.read_csv(p)
    d = d[(d.model == model) & (d.footfall == "planned")]
    return float(np.quantile(d["period_error"], 0.9)) if len(d) else float("nan")


def run(cfg) -> dict:
    name = cfg["forecast"].get("model", "linear_drivers")
    h = cfg["forecast"]["horizon"]
    hist = warehouse.site_daily(cfg)
    end = hist["day"].max()
    q = band(cfg, name)

    # 12 months ahead, all sites (history + plan), plus the last month of history for the growth base.
    base_start = end.replace(day=1)
    horizon_end = (end + pd.offsets.MonthEnd(12)).normalize()
    fut = _future(cfg, hist, end + pd.Timedelta(days=1), horizon_end)
    pred = models.predict(name, hist, fut)
    base_hist = hist[hist["day"] < base_start]
    base = _future(cfg, base_hist, base_start, end)
    base = models.predict(name, base_hist, base[base["day"] <= end])

    daily = pred[pred["day"] <= end + pd.Timedelta(days=h)][["day", "site", "yhat"]].copy()
    daily["lo"] = daily["yhat"] * (1 - q)
    daily["hi"] = daily["yhat"] * (1 + q)
    warehouse.write(cfg, "forecast_daily", daily)

    mix = warehouse.read(
        cfg,
        f"""
        select site, environment, team, sum(cost) / sum(sum(cost)) over (partition by site) as share
        from gold.fct_site_env_team_daily where day > date '{(end - pd.Timedelta(days=28)).date()}'
        group by 1, 2, 3""",
    )
    split = daily.merge(mix, on="site")
    split["yhat"] = split["yhat"] * split["share"]
    warehouse.write(cfg, "forecast_env_team", split[["day", "site", "environment", "team", "yhat"]])

    pred["month"] = pred["day"].dt.to_period("M").astype(str)
    monthly = pred.groupby(["site", "month"]).agg(cost=("yhat", "sum"), days=("yhat", "size")).reset_index()
    warehouse.write(cfg, "forecast_monthly", monthly)

    def per_day(df):
        g = df.groupby(df["day"].dt.to_period("M"))
        return pd.DataFrame(
            {
                "sites": df.groupby([df["day"].dt.to_period("M"), "day"])["site"].nunique().groupby(level=0).mean(),
                "sensors": g["sensors"].sum() / g["day"].nunique(),
                "people": g["people"].sum() / g["day"].nunique(),
                "cost": g["yhat"].sum() / g["day"].nunique(),
            }
        )

    b = per_day(base).iloc[-1]
    f = per_day(pred)
    growth = {k: [round(float(v), 4) for v in (f[k] / b[k]).to_numpy()] for k in ("sites", "sensors", "people", "cost")}
    out = {
        "model": name,
        "history_end": end.date().isoformat(),
        "base_month": str(base_start.to_period("M")),
        "months": [str(p) for p in f.index],
        "growth": growth,
        "base": {k: round(float(b[k]), 2) for k in ("sites", "sensors", "people", "cost")},
        "band_28d_p90": round(q, 4),
    }
    cfg.reports.mkdir(parents=True, exist_ok=True)
    (cfg.reports / "growth.json").write_text(json.dumps(out, indent=2))
    piv = monthly.pivot(index="site", columns="month", values="cost").round(0)
    (cfg.reports / "forecast_monthly.json").write_text(
        json.dumps({"model": name, "currency": "USD", "sites": piv.fillna(0).to_dict(orient="index")}, indent=2)
    )
    return out
