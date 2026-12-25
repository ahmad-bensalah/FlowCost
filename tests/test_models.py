import numpy as np
import pandas as pd
import pytest

from flowcost import backtest, models


def _split(df, days=28):
    origin = df["day"].max() - pd.Timedelta(days=days)
    hist, fut = df[df.day <= origin], df[df.day > origin].copy()
    fut["people"] = fut["scheduled_people"]
    return hist, fut


@pytest.mark.parametrize("name", ["seasonal_naive", "lgbm_lags", "lgbm_drivers", "linear_drivers", "autoets"])
def test_every_model_predicts_every_row(site_daily, name):
    hist, fut = _split(site_daily)
    out = models.predict(name, hist, fut)
    assert len(out) == len(fut) and out["yhat"].notna().all() and (out["yhat"] >= 0).all()


def test_driver_model_beats_seasonal_naive_on_held_out_month(site_daily):
    hist, fut = _split(site_daily)
    err = {}
    for n in ("seasonal_naive", "linear_drivers"):
        p = models.predict(n, hist, fut)
        err[n] = backtest.score(p["cost"], p["yhat"])["smape"]
    assert err["linear_drivers"] < err["seasonal_naive"]


def test_cumulative_drivers_continue_from_history(site_daily):
    hist, fut = _split(site_daily)
    f = models._cum(hist, fut)
    for site, g in f.groupby("site"):
        last = hist[hist.site == site]["cum_people"].iloc[-1]
        assert g["cum_people"].iloc[0] == pytest.approx(last + g["people"].iloc[0])


def test_score():
    s = backtest.score(np.array([100.0, 100.0]), np.array([90.0, 110.0]))
    assert s["mape"] == pytest.approx(0.1) and s["period_error"] == pytest.approx(0.0)
