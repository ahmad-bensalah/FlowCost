"""Monthly AWS cost of a site that does not exist yet, as P10 / P50 / P90.

Training rows: every full month of every live site (gold.fct_unit_cost_monthly).
Model: one quantile regression per quantile on log(monthly cost) with
    log(sensors), log(yearly people), station flag, log(1 + months live), log(month footfall index)
The footfall index is the seasonal shape of the site's kind (seed/footfall_profile.json), so a
site opening in August is priced with August traffic.

Quantile regression on months alone gives bands that are too narrow for a new site: months of
one site are alike, and what is uncertain is how a new site differs from the others. So the band
is calibrated on sites, not months: P10 and P90 are the P50 times the 10th and 90th percentiles
of exp(leave-one-site-out log residuals).

Validation: leave one site out, nested. Each site's months are predicted by a model fitted on
the other sites only, with a band calibrated on the other sites only, and we count how often
the actual month falls inside [P10, P90]. The raw quantile-regression band is scored the same
way. The baseline is the median cost per sensor-month of the other sites times the sensors.
"""

from __future__ import annotations

import json
import warnings

import numpy as np
import pandas as pd

from . import warehouse

FEATURES = ["log_sensors", "log_people", "station", "log_age", "log_season"]


def _season(cfg, kind: pd.Series, month: pd.Series) -> np.ndarray:
    prof = cfg.profile
    air = np.array(prof["airport"]["month_index"])
    stn = np.array(prof["station"]["month_index"])
    idx = np.where(kind == "station", stn[month - 1], air[month - 1])
    return np.log(idx)


def frame(cfg) -> pd.DataFrame:
    df = warehouse.read(
        cfg,
        """
        select u.month, u.site, u.kind, u.days_live, u.cost, u.sensors, s.yearly_people, s.go_live
        from gold.fct_unit_cost_monthly u join silver.stg_sites s using (site)""",
    )
    df["month"] = pd.to_datetime(df["month"])
    df["go_live"] = pd.to_datetime(df["go_live"])
    full = df["days_live"] == df["month"].dt.days_in_month
    df = df[full].copy()
    df["age"] = (df["month"] - df["go_live"]).dt.days / 30.44
    return features(cfg, df)


def features(cfg, df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    df["log_sensors"] = np.log(df["sensors"])
    df["log_people"] = np.log(df["yearly_people"])
    df["station"] = (df["kind"] == "station").astype(float)
    df["log_age"] = np.log1p(df["age"].clip(lower=0))
    df["log_season"] = _season(cfg, df["kind"], df["month"].dt.month)
    return df


def fit(df: pd.DataFrame, quantiles) -> dict:
    import statsmodels.api as sm

    x = sm.add_constant(df[FEATURES], has_constant="add")
    y = np.log(df["cost"])
    out = {}
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        for q in quantiles:
            out[q] = sm.QuantReg(y, x).fit(q=q, max_iter=5000)
    return out


def predict(fits: dict, df: pd.DataFrame) -> pd.DataFrame:
    import statsmodels.api as sm

    x = sm.add_constant(df[FEATURES], has_constant="add")
    out = pd.DataFrame(index=df.index)
    for q, m in fits.items():
        out[f"p{int(round(q * 100))}"] = np.exp(m.predict(x))
    cols = sorted(out.columns, key=lambda c: int(c[1:]))
    out[cols] = np.sort(out[cols].to_numpy(), axis=1)  # no crossing quantiles
    return out


def residuals(df: pd.DataFrame, quantiles) -> np.ndarray:
    """log(actual / P50) of every month, each site predicted by a model that never saw it."""
    out = []
    for site in df["site"].unique():
        train, test = df[df.site != site], df[df.site == site]
        p50 = predict(fit(train, [0.5]), test)["p50"]
        out.append(np.log(test["cost"].to_numpy() / p50.to_numpy()))
    return np.concatenate(out)


def calibrated(fits: dict, cal: np.ndarray, quantiles, df: pd.DataFrame) -> pd.DataFrame:
    p = predict({0.5: fits[0.5]}, df)
    lo, hi = np.quantile(cal, [quantiles[0], quantiles[-1]])
    return pd.DataFrame({"p10": p["p50"] * np.exp(lo), "p50": p["p50"], "p90": p["p50"] * np.exp(hi)}, index=df.index)


def loso(cfg, df: pd.DataFrame) -> dict:
    qs = cfg["estimate"]["quantiles"]
    lo, mid, hi = (f"p{int(round(q * 100))}" for q in qs)
    rows = []
    for site in sorted(df["site"].unique()):
        train, test = df[df.site != site], df[df.site == site]
        if len(test) < cfg["estimate"]["min_months_live"]:
            continue
        fits = fit(train, qs)
        raw = predict(fits, test)
        p = calibrated(fits, residuals(train, qs), qs, test)
        per_sensor = (train["cost"] / train["sensors"]).median()
        base = per_sensor * test["sensors"]
        for (_, t), (_, r), (_, w), b in zip(test.iterrows(), p.iterrows(), raw.iterrows(), base, strict=True):
            rows.append(
                {
                    "site": site,
                    "month": t["month"].date().isoformat(),
                    "actual": t["cost"],
                    "p10": r["p10"],
                    "p50": r["p50"],
                    "p90": r["p90"],
                    "raw_p10": w[lo],
                    "raw_p90": w[hi],
                    "baseline": b,
                }
            )
    d = pd.DataFrame(rows)
    del mid
    inside = (d["actual"] >= d["p10"]) & (d["actual"] <= d["p90"])
    raw_inside = (d["actual"] >= d["raw_p10"]) & (d["actual"] <= d["raw_p90"])
    ape = (d["p50"] - d["actual"]).abs() / d["actual"]
    bape = (d["baseline"] - d["actual"]).abs() / d["actual"]
    by_site = (
        d.assign(inside=inside, ape=ape, bape=bape)
        .groupby("site")
        .agg(
            months=("actual", "size"), coverage=("inside", "mean"), p50_mape=("ape", "mean"), baseline_mape=("bape", "mean")
        )
    )
    return {
        "site_months": int(len(d)),
        "sites": int(d["site"].nunique()),
        "p10_p90_coverage": round(float(inside.mean()), 4),
        "raw_quantreg_coverage": round(float(raw_inside.mean()), 4),
        "mean_band_width": round(float(((d["p90"] - d["p10"]) / d["p50"]).mean()), 4),
        "p50_mape": round(float(ape.mean()), 4),
        "baseline_per_sensor_mape": round(float(bape.mean()), 4),
        "below_p10": round(float((d["actual"] < d["p10"]).mean()), 4),
        "above_p90": round(float((d["actual"] > d["p90"]).mean()), 4),
        "by_site": by_site.round(4).reset_index().to_dict(orient="records"),
    }


def estimate(
    cfg, fits: dict, cal: np.ndarray, *, kind: str, sensors: float, yearly_people: float, go_live: str, months: int = 12
) -> list[dict]:
    """P10/P50/P90 for the first `months` full months after go-live (sensors at full count)."""
    start = pd.Timestamp(go_live).to_period("M") + 1
    rows = []
    for i in range(months):
        m = (start + i).to_timestamp()
        rows.append(
            {
                "month": m,
                "kind": kind,
                "sensors": sensors,
                "yearly_people": yearly_people,
                "age": (m - pd.Timestamp(go_live)).days / 30.44,
            }
        )
    df = features(cfg, pd.DataFrame(rows))
    p = calibrated(fits, cal, cfg["estimate"]["quantiles"], df)
    p.insert(0, "month", df["month"].dt.strftime("%Y-%m"))
    return [{k: (round(float(v), 2) if k != "month" else v) for k, v in r.items()} for r in p.to_dict(orient="records")]


def run(cfg) -> dict:
    df = frame(cfg)
    qs = cfg["estimate"]["quantiles"]
    fits = fit(df, qs)
    cal = residuals(df, qs)
    val = loso(cfg, df)
    planned = {}
    for p in cfg.plan:
        if "sensors_added" in p:
            continue
        planned[p["site"]] = {
            "kind": p["kind"],
            "sensors": p["sensors"],
            "yearly_people": p["yearly_people"],
            "go_live": p["go_live"],
            "months": estimate(
                cfg, fits, cal, kind=p["kind"], sensors=p["sensors"], yearly_people=p["yearly_people"], go_live=p["go_live"]
            ),
        }
    coef = {f"q{int(q * 100)}": {k: round(float(v), 4) for k, v in m.params.items()} for q, m in fits.items()}
    band = [round(float(np.exp(x)), 4) for x in np.quantile(cal, [qs[0], qs[-1]])]
    out = {
        "training_site_months": int(len(df)),
        "training_sites": int(df["site"].nunique()),
        "validation": val,
        "band_multipliers": band,
        "planned_sites": planned,
        "coefficients": coef,
    }
    cfg.reports.mkdir(parents=True, exist_ok=True)
    (cfg.reports / "new_site_estimate.json").write_text(json.dumps(out, indent=2))
    return out
