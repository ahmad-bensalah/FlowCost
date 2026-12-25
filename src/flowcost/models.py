"""Forecast models, all with one interface: predict(name, hist, fut) -> fut with a `yhat` column.

hist: gold.fct_site_daily rows up to the forecast origin (all sites).
fut:  rows for the days to forecast, with the drivers known at the origin:
      sensors from the deployment plan, flights and published events, holidays, and
      `people` = the footfall the model may use (the schedule-implied footfall by default).

Models
- seasonal_naive : the last 7 days, repeated.
- autoets        : StatsForecast AutoETS, weekly season, one model per site.
- autoarima      : StatsForecast AutoARIMA, weekly season, one model per site.
- lgbm_lags      : one LightGBM over all sites, calendar + lags >= horizon. No drivers.
- lgbm_drivers   : lgbm_lags + the business drivers.
- linear_drivers : one linear regression over all sites on the drivers only (no site id),
                   positive coefficients. Because it has no site id it also prices sites
                   that have no history yet.
"""

from __future__ import annotations

import warnings

import numpy as np
import pandas as pd

LAGS = (28, 35, 42)
LINEAR = ["sensors", "people_k", "sensor_share", "cum_people_lc", "cum_people_nolc", "cum_sd_lc", "cum_sd_nolc"]


def _cum(hist: pd.DataFrame, fut: pd.DataFrame) -> pd.DataFrame:
    """Cumulative drivers in the forecast window, continued from the last observed value."""
    fut = fut.sort_values(["site", "day"]).copy()
    last = hist.sort_values("day").groupby("site")[["cum_people", "cum_sensor_days"]].last()
    base_p = fut["site"].map(last["cum_people"]).fillna(0)
    base_s = fut["site"].map(last["cum_sensor_days"]).fillna(0)
    fut["cum_people"] = base_p + fut.groupby("site")["people"].cumsum()
    fut["cum_sensor_days"] = base_s + fut.groupby("site")["sensors"].cumsum()
    return fut


def driver_features(df: pd.DataFrame) -> pd.DataFrame:
    x = pd.DataFrame(index=df.index)
    lc = df["lifecycle"].astype(bool).to_numpy()
    x["sensors"] = df["sensors"]
    x["people_k"] = df["people"] / 1000
    x["sensor_share"] = df["sensors"] / df.groupby("day")["sensors"].transform("sum")
    x["cum_people_lc"] = np.where(lc, df["cum_people"] / 1e6, 0)
    x["cum_people_nolc"] = np.where(lc, 0, df["cum_people"] / 1e6)
    x["cum_sd_lc"] = np.where(lc, df["cum_sensor_days"] / 1e3, 0)
    x["cum_sd_nolc"] = np.where(lc, 0, df["cum_sensor_days"] / 1e3)
    return x


def _calendar(df: pd.DataFrame) -> pd.DataFrame:
    x = pd.DataFrame(index=df.index)
    x["dow"] = df["day"].dt.day_of_week
    x["month"] = df["day"].dt.month
    x["doy"] = df["day"].dt.day_of_year
    x["site_code"] = df["site"].astype("category").cat.codes
    return x


def _lags(series: pd.DataFrame, rows: pd.DataFrame) -> pd.DataFrame:
    """Lag features for `rows`, read from the observed cost in `series` (never from the forecast window)."""
    s = series.set_index(["site", "day"])["cost"]
    x = pd.DataFrame(index=rows.index)
    for lag in LAGS:
        key = pd.MultiIndex.from_arrays([rows["site"], rows["day"] - pd.Timedelta(days=lag)])
        x[f"lag{lag}"] = s.reindex(key).to_numpy()
    roll7 = series.sort_values("day").groupby("site")["cost"].transform(lambda c: c.rolling(7, min_periods=1).mean())
    r = pd.Series(roll7.to_numpy(), index=pd.MultiIndex.from_frame(series[["site", "day"]]))
    key = pd.MultiIndex.from_arrays([rows["site"], rows["day"] - pd.Timedelta(days=28)])
    x["roll7_lag28"] = r.reindex(key).to_numpy()
    return x


def _prep(hist: pd.DataFrame, fut: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    hist = hist.copy()
    hist["people"] = hist["people_tracked"]
    fut = _cum(hist, fut)
    cats = sorted(set(hist["site"]) | set(fut["site"]))
    for d in (hist, fut):
        d["site"] = pd.Categorical(d["site"], categories=cats)
    return hist, fut


def _lgbm(hist, fut, *, drivers: bool) -> np.ndarray:
    import lightgbm as lgb

    def xs(rows):
        parts = [_calendar(rows), _lags(hist, rows)]
        if drivers:
            parts.append(driver_features(rows))
            parts.append(rows[["holiday", "event", "flights"]].astype(float))
        return pd.concat(parts, axis=1)

    xh = xs(hist)
    ok = xh["lag42"].notna()
    model = lgb.LGBMRegressor(
        n_estimators=400,
        learning_rate=0.05,
        num_leaves=31,
        min_child_samples=10,
        subsample=0.9,
        subsample_freq=1,
        colsample_bytree=0.9,
        verbose=-1,
        random_state=0,
    )
    model.fit(xh[ok], hist.loc[ok, "cost"])
    return model.predict(xs(fut))


def fit_linear(hist: pd.DataFrame):
    from sklearn.linear_model import LinearRegression

    h = hist.copy()
    if "people" not in h:
        h["people"] = h["people_tracked"]
    m = LinearRegression(positive=True)
    m.fit(driver_features(h)[LINEAR], h["cost"])
    return m


def _linear(hist, fut) -> np.ndarray:
    return fit_linear(hist).predict(driver_features(fut)[LINEAR])


def _statsforecast(hist, fut, model) -> np.ndarray:
    from statsforecast import StatsForecast

    h = hist[["site", "day", "cost"]].rename(columns={"site": "unique_id", "day": "ds", "cost": "y"})
    h["unique_id"] = h["unique_id"].astype(str)
    horizon = fut.groupby("site", observed=True).size().max()
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        sf = StatsForecast(models=[model], freq="D", n_jobs=1)
        out = sf.forecast(df=h, h=int(horizon))
    col = [c for c in out.columns if c not in ("unique_id", "ds")][0]
    key = pd.MultiIndex.from_arrays([out["unique_id"], pd.to_datetime(out["ds"])])
    pred = pd.Series(out[col].to_numpy(), index=key)
    return pred.reindex(pd.MultiIndex.from_arrays([fut["site"].astype(str), fut["day"]])).to_numpy()


def _seasonal_naive(hist, fut) -> np.ndarray:
    last = hist.sort_values("day").groupby("site", observed=True).tail(7)
    by = {(s, d.weekday()): c for s, d, c in zip(last["site"].astype(str), last["day"], last["cost"], strict=True)}
    return np.array([by.get((s, d.weekday()), np.nan) for s, d in zip(fut["site"].astype(str), fut["day"], strict=True)])


def predict(name: str, hist: pd.DataFrame, fut: pd.DataFrame) -> pd.DataFrame:
    hist, fut = _prep(hist, fut)
    if name == "seasonal_naive":
        y = _seasonal_naive(hist, fut)
    elif name == "autoets":
        from statsforecast.models import AutoETS

        y = _statsforecast(hist, fut, AutoETS(season_length=7))
    elif name == "autoarima":
        from statsforecast.models import AutoARIMA

        y = _statsforecast(hist, fut, AutoARIMA(season_length=7))
    elif name == "lgbm_lags":
        y = _lgbm(hist, fut, drivers=False)
    elif name == "lgbm_drivers":
        y = _lgbm(hist, fut, drivers=True)
    elif name == "linear_drivers":
        y = _linear(hist, fut)
    else:
        raise ValueError(f"unknown model {name}")
    fut = fut.copy()
    fut["site"] = fut["site"].astype(str)
    fut["yhat"] = np.clip(y, 0, None)
    return fut
