"""Business drivers per site and day: footfall, flight schedule, holidays, events, sensors.

The shapes come from src/flowcost/seed/footfall_profile.json (fitted coefficients, see
scripts/snapshot_seed.py). Everything else is set in config.toml. The same function builds the
history (with noise, the "actual" people tracked) and the plan for future days (no noise: the
schedule-implied footfall that is known in advance).
"""

from __future__ import annotations

import datetime as dt

import holidays
import numpy as np
import pandas as pd

RAMP_DAYS = 42  # days from go-live until every sensor of a site is installed
RAMP_START = 0.3  # share of sensors live on the first day


def _date(x) -> dt.date:
    return x if isinstance(x, dt.date) else dt.date.fromisoformat(str(x))


def all_sites(cfg) -> list[dict]:
    """History sites plus signed sites from the plan (expansions are folded into sensors_on)."""
    sites = [dict(s) for s in cfg.sites]
    for p in cfg.plan:
        if "sensors_added" not in p:
            sites.append({**p, "id": p["site"], "lifecycle": True})
    return sites


def sensors_on(cfg, site: dict, days: pd.DatetimeIndex) -> np.ndarray:
    """Sensors sending data each day: a linear ramp after go-live, then plan expansions."""
    start = pd.Timestamp(cfg["generator"]["start"])
    live = pd.Timestamp(site["go_live"])
    age = (days - live).days.to_numpy()
    if live <= start:
        frac = np.where(age >= 0, 1.0, 0.0)
    else:
        frac = np.clip(RAMP_START + (1 - RAMP_START) * age / RAMP_DAYS, 0, 1)
        frac = np.where(age >= 0, frac, 0.0)
    n = frac * site["sensors"]
    for p in cfg.plan:
        if p.get("site") == site["id"] and "sensors_added" in p:
            a = (days - pd.Timestamp(p["go_live"])).days.to_numpy()
            n = n + np.where(a >= 0, np.clip(RAMP_START + (1 - RAMP_START) * a / RAMP_DAYS, 0, 1), 0) * p["sensors_added"]
    return np.round(n)


def event_days(cfg, site: dict, days: pd.DatetimeIndex, rng: np.random.Generator) -> dict[pd.Timestamp, float]:
    """Published event days at a station (fairs, concerts): known in advance, footfall x1.5..x2.0."""
    if site["kind"] != "station":
        return {}
    fr = holidays.country_holidays("FR", years=sorted(set(days.year)))
    per_year = cfg["generator"]["events_per_station"]
    n = max(1, round(per_year * len(days) / 365))
    pool = [d for d in days if d.date() not in fr]
    picks = rng.choice(len(pool), size=min(n, len(pool)), replace=False)
    return {pool[i]: float(rng.uniform(1.5, 2.0)) for i in sorted(picks)}


def build(cfg, start, end, *, actual: bool, sites: list[dict] | None = None, seed: int | None = None) -> pd.DataFrame:
    g = cfg["generator"]
    prof = cfg.profile
    days = pd.date_range(_date(start), _date(end), freq="D")
    rng = np.random.default_rng(g["seed"] if seed is None else seed)
    fr = holidays.country_holidays("FR", years=sorted(set(days.year)))
    is_hol = np.array([d.date() in fr for d in days])
    t_years = (days - pd.Timestamp(g["start"])).days.to_numpy() / 365.25
    frames = []
    for site in sites or all_sites(cfg):
        base = site["yearly_people"] / 365.0
        if site["kind"] == "airport":
            a = prof["airport"]
            month = np.array(a["month_index"])[days.month - 1]
            wd = np.array(g["airport_weekday_index"])[days.day_of_week]
            wd = wd / np.mean(g["airport_weekday_index"])
            expected = base * month * wd * (1 + a["yoy_growth"]) ** t_years
            per_flight = g["seats_per_flight"] * g["load_factor"]
            flights = np.round(expected / per_flight)
            scheduled = flights * per_flight
            noise_sd = 0.04
            events = np.zeros(len(days), bool)
        else:
            s = prof["station"]
            month = np.array(s["month_index"])[days.month - 1]
            wd = np.array(s["weekday_index"])[days.day_of_week]
            hol = np.where(is_hol, s["holiday_index"], 1.0)
            ev = event_days(cfg, site, days, rng)
            ev_mult = np.array([ev.get(d, 1.0) for d in days])
            events = ev_mult > 1
            scheduled = base * month * wd * hol * ev_mult
            flights = np.zeros(len(days))
            noise_sd = s["log_noise_sd"]
        noise = np.exp(rng.normal(0, noise_sd, len(days))) if actual else np.ones(len(days))
        sensors = sensors_on(cfg, site, days)
        coverage = sensors / site["sensors"]
        frames.append(
            pd.DataFrame(
                {
                    "day": days.date,
                    "site": site["id"],
                    "kind": site["kind"],
                    "customer": site["customer"],
                    "holiday": is_hol,
                    "event": events,
                    "flights": flights.astype(int),
                    "sensors": sensors.astype(int),
                    "scheduled_people": np.round(scheduled * coverage),
                    "people_tracked": np.round(scheduled * noise * coverage),
                }
            )
        )
    return pd.concat(frames, ignore_index=True)
