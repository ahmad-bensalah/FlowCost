import numpy as np
import pandas as pd

from flowcost import config, drivers


def test_profiles_are_normalised_seasonal_indices():
    cfg = config.load()
    air = np.array(cfg.profile["airport"]["month_index"])
    stn = cfg.profile["station"]
    assert air.shape == (12,) and abs(air.mean() - 1) < 0.02
    assert air[7] > air[0]  # August above January
    assert stn["month_index"][7] < 0.8  # Paris rail traffic drops in August
    assert stn["holiday_index"] < 1 and stn["weekday_index"][6] < stn["weekday_index"][1]


def test_actual_footfall_is_noisy_planned_is_not():
    cfg = config.load()
    site = [s for s in cfg.sites if s["id"] == "stn-01"]
    a = drivers.build(cfg, "2025-03-01", "2025-03-31", actual=True, sites=site)
    p = drivers.build(cfg, "2025-03-01", "2025-03-31", actual=False, sites=site)
    assert (p["people_tracked"] == p["scheduled_people"]).all()
    assert not (a["people_tracked"] == a["scheduled_people"]).all()
    ratio = a["people_tracked"].sum() / a["scheduled_people"].sum()
    assert 0.9 < ratio < 1.1


def test_sensor_ramp_after_go_live():
    cfg = config.load()
    site = next(s for s in cfg.sites if s["id"] == "apt-05")
    days = pd.date_range("2025-05-01", "2025-07-31")
    n = drivers.sensors_on(cfg, site, days)
    assert n[days < pd.Timestamp(site["go_live"])].max() == 0
    assert n[-1] == site["sensors"]
    live = n[n > 0]
    assert live[0] < site["sensors"] * 0.5 and np.all(np.diff(live) >= 0)


def test_plan_sites_and_expansions():
    cfg = config.load()
    ids = {s["id"] for s in drivers.all_sites(cfg)}
    assert {"apt-07", "stn-07", "apt-08"} <= ids
    apt01 = next(s for s in cfg.sites if s["id"] == "apt-01")
    n = drivers.sensors_on(cfg, apt01, pd.date_range("2027-01-01", "2027-01-02"))
    assert n[0] == apt01["sensors"] + 120
