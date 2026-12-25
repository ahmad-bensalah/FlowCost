"""FlowCost dashboard: `streamlit run dashboard/app.py` (reads the warehouse and reports/ only)."""

from __future__ import annotations

import json

import altair as alt
import duckdb
import pandas as pd
import streamlit as st

from flowcost import config, estimate

st.set_page_config(page_title="FlowCost", layout="wide")
cfg = config.load()


@st.cache_data(ttl=300)
def q(sql: str) -> pd.DataFrame:
    with duckdb.connect(str(cfg.warehouse), read_only=True) as con:
        return con.execute(sql).df()


def report(name: str) -> dict:
    return json.loads((cfg.reports / f"{name}.json").read_text())


@st.cache_resource
def estimator():
    df = estimate.frame(cfg)
    qs = cfg["estimate"]["quantiles"]
    return estimate.fit(df, qs), estimate.residuals(df, qs)


st.title("FlowCost")
st.caption("Driver-based AWS cost per customer site: forecast, unit cost, anomalies, new sites, savings, tags.")
sites = q("select site from silver.stg_sites where not planned order by 1")["site"].tolist()
tab = st.tabs(["Site forecast", "Unit cost", "Anomalies", "New site", "Savings", "Tags"])

with tab[0]:
    site = st.selectbox("Site", sites, index=0)
    hist = q(f"select day, cost, people_tracked from gold.fct_site_daily where site = '{site}' and day > date '2026-01-01'")
    fc = q(f"select day, yhat, lo, hi from ml.forecast_daily where site = '{site}'")
    exp = q(f"select day, exp, flag from ml.expected_cost where site = '{site}'")
    base = alt.Chart(hist).mark_line(color="#1f2937").encode(x="day:T", y=alt.Y("cost:Q", title="USD per day"))
    band = alt.Chart(fc).mark_area(opacity=0.2, color="#2563eb").encode(x="day:T", y="lo:Q", y2="hi:Q")
    line = alt.Chart(fc).mark_line(color="#2563eb", strokeDash=[4, 3]).encode(x="day:T", y="yhat:Q")
    flags = (
        alt.Chart(exp[exp["flag"]].merge(hist, on="day"))
        .mark_point(color="#dc2626", size=60, filled=True)
        .encode(x="day:T", y="cost:Q")
    )
    st.altair_chart((band + base + line + flags).properties(height=320), use_container_width=True)
    st.caption("Black: allocated daily cost. Blue: 90-day driver forecast with its backtest band. Red: anomaly days.")
    mix = q(
        f"select environment, team, round(sum(yhat), 0) as next_90d_usd from ml.forecast_env_team where site = '{site}' group by 1, 2 order by 3 desc"
    )
    st.dataframe(mix, hide_index=True)

with tab[1]:
    u = pd.DataFrame(report("unit_cost")["monthly"])
    chart = (
        alt.Chart(u[u["days_live"] >= 28])
        .mark_line(point=True)
        .encode(x=alt.X("month:O"), y=alt.Y("cost_per_1k_people:Q", title="USD per 1,000 people tracked"), color="site:N")
    )
    st.altair_chart(chart.properties(height=360), use_container_width=True)
    st.dataframe(pd.DataFrame(report("unit_cost")["last_month_by_site"]), hide_index=True)

with tab[2]:
    a = report("anomalies")
    c1, c2 = st.columns(2)
    for col, kind in ((c1, "driver"), (c2, "seasonal_naive")):
        d = a["detectors"][kind]
        col.metric(
            f"{kind} detector",
            f"{d['true_incidents']} / {d['incidents']} true",
            f"{d['false_alarms']} false alarms",
            delta_color="inverse",
        )
    inc = pd.DataFrame(a["incidents_driver"])
    if not inc.empty:
        st.dataframe(inc[["site", "start", "days", "excess", "main_cause", "top_resource", "group_share"]], hide_index=True)

with tab[3]:
    with st.form("new"):
        kind = st.radio("Kind", ["airport", "station"], horizontal=True)
        sensors = st.number_input("Sensors", 10, 2000, 150)
        people = st.number_input("People per year", 100_000, 100_000_000, 11_000_000, step=500_000)
        go = st.date_input("Go-live", pd.Timestamp("2026-09-07"))
        ok = st.form_submit_button("Estimate")
    if ok:
        fits, cal = estimator()
        rows = pd.DataFrame(
            estimate.estimate(cfg, fits, cal, kind=kind, sensors=sensors, yearly_people=people, go_live=str(go))
        )
        st.altair_chart(
            (
                alt.Chart(rows).mark_area(opacity=0.25).encode(x="month:O", y="p10:Q", y2="p90:Q")
                + alt.Chart(rows).mark_line(point=True).encode(x="month:O", y=alt.Y("p50:Q", title="USD per month"))
            ).properties(height=300),
            use_container_width=True,
        )
        st.dataframe(rows, hide_index=True)
        v = report("new_site_estimate")["validation"]
        st.caption(
            f"Leave-one-site-out: actual month inside P10-P90 {v['p10_p90_coverage']:.0%} of "
            f"{v['site_months']} site-months; P50 error {v['p50_mape']:.1%}."
        )

with tab[4]:
    s = report("savings")
    st.metric(
        "Monthly saving found", f"${s['monthly_saving_total']:,.0f}", f"of ${s['monthly_cost_last_30d']:,.0f} per month"
    )
    st.dataframe(pd.DataFrame(s["items"]).drop(columns=["covered"], errors="ignore"), hide_index=True)

with tab[5]:
    t = report("tag_coverage")
    cov = pd.DataFrame(t["monthly"])
    st.altair_chart(
        alt.Chart(cov)
        .mark_line(point=True)
        .encode(x="month:O", y=alt.Y("coverage:Q", scale=alt.Scale(domain=[0.8, 1])), color="tag_key:N")
        .properties(height=300),
        use_container_width=True,
    )
    st.dataframe(pd.DataFrame(t["allocation_last_month"]), hide_index=True)
    st.dataframe(pd.DataFrame(t["untagged_resources_30d"]), hide_index=True)
