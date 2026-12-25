"""Rolling-origin backtest of the forecast models on the daily cost of each site.

Each origin trains on everything up to that day and forecasts the next `horizon` days. The
last origin's window ends on the last day of history. A site enters an origin once it has
MIN_SITE_DAYS of history, for every model alike.

Two footfall inputs are scored for the driver models:
- planned (the default, and the only one that exists at forecast time): the footfall implied
  by the flight schedule, the published events and the calendar;
- actual: the footfall that was then measured. It is an upper bound, not a usable forecast.
"""

from __future__ import annotations

import json
import time

import numpy as np
import pandas as pd

from . import models, warehouse

MIN_SITE_DAYS = 56
DRIVER_MODELS = {"lgbm_drivers", "linear_drivers"}


def windows(cfg, days: pd.Series) -> list[pd.Timestamp]:
    b = cfg["backtest"]
    last = days.max()
    first = last - pd.Timedelta(days=b["horizon"])
    return sorted(first - pd.Timedelta(days=b["step"] * i) for i in range(b["origins"]))


def score(y: np.ndarray, yhat: np.ndarray) -> dict:
    y, yhat = np.asarray(y, float), np.asarray(yhat, float)
    return {
        "mape": float(np.mean(np.abs(y - yhat) / np.abs(y))),
        "smape": float(np.mean(2 * np.abs(y - yhat) / (np.abs(y) + np.abs(yhat)))),
        "period_error": float(abs(y.sum() - yhat.sum()) / y.sum()),
    }


def run(cfg) -> dict:
    b = cfg["backtest"]
    df = warehouse.site_daily(cfg)
    rows = []
    timing: dict[str, float] = {}
    for origin in windows(cfg, df["day"]):
        hist = df[df["day"] <= origin]
        age = hist.groupby("site")["day"].count()
        sites = age[age >= MIN_SITE_DAYS].index
        hist = hist[hist["site"].isin(sites)]
        fut = df[(df["day"] > origin) & (df["day"] <= origin + pd.Timedelta(days=b["horizon"])) & df["site"].isin(sites)]
        for name in b["models"]:
            variants = ["planned", "actual"] if name in DRIVER_MODELS else ["planned"]
            for variant in variants:
                f = fut.copy()
                f["people"] = f["scheduled_people"] if variant == "planned" else f["people_tracked"]
                t0 = time.perf_counter()
                pred = models.predict(name, hist, f)
                timing[name] = timing.get(name, 0.0) + time.perf_counter() - t0
                for site, g in pred.groupby("site"):
                    rows.append(
                        {
                            "model": name,
                            "footfall": variant,
                            "origin": origin.date().isoformat(),
                            "site": site,
                            **score(g["cost"], g["yhat"]),
                        }
                    )
    detail = pd.DataFrame(rows)
    summary = (
        detail.groupby(["model", "footfall"])[["mape", "smape", "period_error"]].mean().reset_index().sort_values("smape")
    )
    deployable = summary[summary["footfall"] == "planned"]
    best = deployable.iloc[0]["model"]
    out = {
        "horizon_days": b["horizon"],
        "origins": [o.date().isoformat() for o in windows(cfg, df["day"])],
        "sites_per_origin": detail[detail.model == best].groupby("origin")["site"].nunique().to_dict(),
        "series_windows": int(len(detail[(detail.model == best) & (detail.footfall == "planned")])),
        "best_model": best,
        "seconds": {k: round(v, 1) for k, v in timing.items()},
        "results": summary.round(4).to_dict(orient="records"),
    }
    cfg.reports.mkdir(parents=True, exist_ok=True)
    (cfg.reports / "backtest.json").write_text(json.dumps(out, indent=2))
    detail.round(5).to_csv(cfg.reports / "backtest_by_site.csv", index=False)
    by_kind = detail[(detail.footfall == "planned")].merge(df[["site", "kind"]].drop_duplicates(), on="site")
    k = by_kind.groupby(["model", "kind"])["smape"].mean().unstack().round(4)
    (cfg.reports / "backtest_by_kind.json").write_text(json.dumps(k.to_dict(orient="index"), indent=2))
    warehouse.write(cfg, "backtest", detail)
    return out
