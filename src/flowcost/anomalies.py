"""Cost anomalies against the driver forecast, each explained by its main driver, service or tag.

Expected cost of a site and day = the driver model (linear_drivers) fed with the footfall that
was actually measured. A day costs more than its drivers explain when

    actual > expected * (1 + q_site)   and   actual - expected > min_excess

where q_site is the `quantile` of the relative residuals of that site on the last `calib_days`
of the training data (the model is refitted every `refit_every` days on everything before the
block, without those calibration days). Consecutive flagged days of a site form one incident.

The same rule with a seasonal-naive expectation (the cost 7 days earlier) is the baseline
detector. Both are scored against data/truth/anomalies.json, which only the scorer reads.

Explanation of an incident: the site's cost in the 28 days before it, per service x usage
type x environment x team, scaled by the expected cost of each incident day, is the expected
mix; the group (and resource) with the largest excess is the cause. When the driver model
itself expects more than half of the excess (footfall above plan, a published event), the
incident is attributed to that driver instead.
"""

from __future__ import annotations

import json

import numpy as np
import pandas as pd

from . import models, warehouse


def _expected(cfg, df: pd.DataFrame, kind: str) -> pd.DataFrame:
    a = cfg["anomaly"]
    end = df["day"].max()
    first = end - pd.Timedelta(days=a["window"] - 1)
    lag = df.set_index(["site", "day"])["cost"]
    out = []
    flagged: set[tuple[str, pd.Timestamp]] = set()  # days already flagged: kept out of later fits and bands
    for i, b0 in enumerate(pd.date_range(first, end, freq=f"{a['refit_every']}D")):
        b1 = min(b0 + pd.Timedelta(days=a["refit_every"] - 1), end)
        lo = b0 - pd.Timedelta(days=28) if i == 0 else b0
        clean = ~pd.Series([(s, d) in flagged for s, d in zip(df["site"], df["day"], strict=True)], index=df.index)
        train = df[(df["day"] < b0) & clean]
        cut = b0 - pd.Timedelta(days=a["calib_days"])
        fit, cal = train[train["day"] < cut].copy(), train[train["day"] >= cut].copy()
        rows = df[(df["day"] >= lo) & (df["day"] <= b1)].copy()
        if kind == "driver":
            m = models.fit_linear(fit)
            for d in (cal, rows):
                d["people"] = d["people_tracked"]
                d["exp"] = m.predict(models.driver_features(d)[models.LINEAR])
        else:
            for d in (cal, rows):
                d["exp"] = lag.reindex(pd.MultiIndex.from_arrays([d["site"], d["day"] - pd.Timedelta(days=7)])).to_numpy()
        cal = cal[cal["exp"] > 0]
        q = ((cal["cost"] - cal["exp"]) / cal["exp"]).groupby(cal["site"]).quantile(a["quantile"])
        rows["q"] = rows["site"].map(q).fillna(q.median() if len(q) else 0.1)
        rows["in_window"] = rows["day"] >= b0
        rows["flag"] = (
            rows["in_window"]
            & (rows["cost"] > rows["exp"] * (1 + rows["q"]))
            & (rows["cost"] - rows["exp"] > a["min_excess"])
        )
        flagged |= set(zip(rows.loc[rows["flag"], "site"], rows.loc[rows["flag"], "day"], strict=True))
        out.append(rows)
    e = pd.concat(out, ignore_index=True)
    return e.drop_duplicates(["site", "day"], keep="last")


def incidents(e: pd.DataFrame) -> list[dict]:
    out = []
    for site, g in e[e["flag"]].sort_values("day").groupby("site"):
        days = list(g["day"])
        start = prev = days[0]
        for d in days[1:] + [None]:
            if d is not None and (d - prev).days <= 2:
                prev = d
                continue
            w = e[(e.site == site) & (e.day >= start) & (e.day <= prev)]
            wk = e[(e.site == site) & (e.day >= start - pd.Timedelta(days=7)) & (e.day <= prev - pd.Timedelta(days=7))]
            out.append(
                {
                    "site": site,
                    "start": start.date().isoformat(),
                    "end": prev.date().isoformat(),
                    "days": int((prev - start).days + 1),
                    "actual": float(w["cost"].sum()),
                    "expected": float(w["exp"].sum()),
                    "excess": float((w["cost"] - w["exp"]).sum()),
                    "footfall_ratio": float(w["people_tracked"].sum() / max(w["scheduled_people"].sum(), 1)),
                    "footfall_vs_week_before": float(w["people_tracked"].sum() / max(wk["people_tracked"].sum(), 1)) - 1,
                    "holiday_week_before": bool(wk["holiday"].any()),
                    "event_days": int(w["event"].sum()),
                }
            )
            if d is not None:
                start = prev = d
    return out


def explain(cfg, inc: dict, e: pd.DataFrame, drv: pd.DataFrame) -> dict:
    s, t0, t1 = inc["site"], pd.Timestamp(inc["start"]), pd.Timestamp(inc["end"])
    b0 = t0 - pd.Timedelta(days=28)
    det = warehouse.read(
        cfg,
        f"""
        select day, product_code, usage_type, environment, team, resource_id, sum(cost) cost
        from gold.fct_cost_allocated
        where site = '{s}' and day between date '{b0.date()}' and date '{t1.date()}'
        group by all""",
    )
    det["day"] = pd.to_datetime(det["day"])
    ex = e[e.site == s].set_index("day")["exp"]
    scale_base = ex.reindex(pd.date_range(b0, t0 - pd.Timedelta(days=1))).mean()
    inc_days = pd.date_range(t0, t1)
    scale = ex.reindex(inc_days).fillna(scale_base).to_numpy() / scale_base

    def top(keys):
        base = det[det.day < t0].groupby(keys)["cost"].sum() / 28
        act = det[det.day >= t0].groupby(keys)["cost"].sum()
        excess = act.sub(base * scale.sum(), fill_value=0).sort_values(ascending=False)
        pos = excess[excess > 0].sum()
        return excess.index[0], float(excess.iloc[0]), float(excess.iloc[0] / pos) if pos > 0 else 0.0

    grp, gx, gshare = top(["product_code", "usage_type", "environment", "team"])
    res, rx, _ = top(["resource_id"])
    act = det[det.day >= t0].groupby("resource_id")["cost"].sum()
    base_r = det[det.day < t0].groupby("resource_id")["cost"].sum() / 28 * scale.sum()
    n_res = int((act.sub(base_r, fill_value=0) > 0.1 * max(rx, 1e-9)).sum())
    # Part of the excess the drivers account for: driver-model expectation minus this detector's own.
    own = e[(e.site == s) & e.day.between(t0, t1)].set_index("day")["exp"]
    dm = drv[(drv.site == s) & drv.day.between(t0, t1)].set_index("day")["exp"]
    driver_part = float((dm - own).clip(lower=0).sum())
    driver_share = driver_part / inc["excess"] if inc["excess"] > 0 else 0.0
    driver = driver_share > 0.5
    if driver:
        what = f"footfall {inc['footfall_vs_week_before']:+.0%} vs a week earlier"
        if inc["event_days"]:
            what += " (published event day)"
        elif inc["holiday_week_before"]:
            what += " (public holiday a week earlier)"
        cause = f"driver: {what}, explains {min(driver_share, 1):.0%} of the excess"
    else:
        cause = f"service: {grp[0]} {grp[1]} (env={grp[2]}, team={grp[3]})"
    return {
        **inc,
        "main_cause": cause,
        "explained_by_driver": bool(driver),
        "driver_share": round(min(driver_share, 1.0), 3),
        "service": grp[0],
        "usage_type": grp[1],
        "environment": grp[2],
        "team": grp[3],
        "group_excess": round(gx, 2),
        "group_share": round(gshare, 3),
        "top_resource": res,
        "resource_excess": round(rx, 2),
        "resources_with_excess": n_res,
    }


def score(cfg, found: list[dict], truth: list[dict]) -> dict:
    w = cfg["anomaly"]["match_window"]
    hit, delays = set(), []
    tp = 0
    for inc in found:
        s0, s1 = pd.Timestamp(inc["start"]), pd.Timestamp(inc["end"])
        m = [
            t
            for t in truth
            if t["site"] == inc["site"]
            and s0 <= pd.Timestamp(t["start"]) + pd.Timedelta(days=t["days"] - 1)
            and s1 >= pd.Timestamp(t["start"])
            and abs((s0 - pd.Timestamp(t["start"])).days) <= max(w, t["days"])
        ]
        inc["matches"] = m[0]["id"] if m else None
        if m:
            tp += 1
            if m[0]["id"] not in hit:
                delays.append((s0 - pd.Timestamp(m[0]["start"])).days)
            hit.add(m[0]["id"])
    fp = [i for i in found if not i["matches"]]
    return {
        "incidents": len(found),
        "true_incidents": tp,
        "false_alarms": len(fp),
        "false_alarms_explained_by_driver": sum(1 for i in fp if i["explained_by_driver"]),
        "precision": round(tp / len(found), 4) if found else None,
        "recall": round(len(hit) / len(truth), 4) if truth else None,
        "found": sorted(hit),
        "mean_delay_days": round(float(np.mean(delays)), 2) if delays else None,
    }


def run(cfg) -> dict:
    df = warehouse.site_daily(cfg)
    truth_file = cfg.data / "truth" / "anomalies.json"
    truth = json.loads(truth_file.read_text()) if truth_file.exists() else []
    result = {"window_days": cfg["anomaly"]["window"], "injected": truth, "detectors": {}}
    keep = _expected(cfg, df, "driver")
    for kind in ("driver", "seasonal_naive"):
        e = keep if kind == "driver" else _expected(cfg, df, kind)
        found = [explain(cfg, i, e, keep) for i in incidents(e)]
        result["detectors"][kind] = score(cfg, found, truth)
        result[f"incidents_{kind}"] = found
    warehouse.write(cfg, "expected_cost", keep[["day", "site", "cost", "exp", "q", "flag"]])
    warehouse.write(
        cfg,
        "anomalies",
        pd.DataFrame(result["incidents_driver"])
        if result["incidents_driver"]
        else pd.DataFrame(columns=["site", "start", "end", "main_cause"]),
    )
    cfg.reports.mkdir(parents=True, exist_ok=True)
    (cfg.reports / "anomalies.json").write_text(json.dumps(result, indent=2, default=str))
    return result
