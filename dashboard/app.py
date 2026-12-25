"""FlowCost dashboard: `streamlit run dashboard/app.py` (reads the warehouse and reports/ only)."""

from __future__ import annotations

import json
from pathlib import Path

import altair as alt
import duckdb
import pandas as pd
import streamlit as st

from flowcost import config, estimate

ROOT = Path(__file__).resolve().parent.parent
LOGO = ROOT / "assets" / "flowcost-logo.svg"
WORDMARK = ROOT / "assets" / "flowcost-wordmark.svg"
INK, ORANGE, BLUE, RED, GREY = "#232F3E", "#E07B1F", "#2563EB", "#DC2626", "#94A3B8"
KIND_COLORS = alt.Scale(domain=["airport", "station"], range=[INK, ORANGE])

st.set_page_config(page_title="FlowCost", page_icon=str(LOGO), layout="wide")
cfg = config.load()

st.markdown(
    """
    <style>
    .block-container {padding-top: 2.2rem; max-width: 1400px;}
    h1 {font-size: 1.9rem !important;}
    [data-testid="stMetricValue"] {font-size: 1.45rem;}
    [data-testid="stMetricLabel"] p {white-space: normal; line-height: 1.25;}
    [data-testid="stSidebarHeader"] {height: auto; padding-top: 1.4rem; padding-bottom: 0.8rem;}
    [data-testid="stSidebarHeader"] img {height: 3rem !important; max-width: 100%;}
    [data-testid="stSidebar"] [data-testid="stCaptionContainer"] {color: #A9B6C6;}
    .fc-sub {color: #5B6878; margin: -0.6rem 0 1.2rem 0; font-size: 0.98rem;}
    </style>
    """,
    unsafe_allow_html=True,
)


@st.cache_data(ttl=300)
def q(sql: str) -> pd.DataFrame:
    with duckdb.connect(str(cfg.warehouse), read_only=True) as con:
        return con.execute(sql).df()


@st.cache_data(ttl=300)
def report(name: str) -> dict:
    return json.loads((cfg.reports / f"{name}.json").read_text())


@st.cache_resource
def estimator():
    df = estimate.frame(cfg)
    qs = cfg["estimate"]["quantiles"]
    return estimate.fit(df, qs), estimate.residuals(df, qs)


def header(title: str, sub: str) -> None:
    st.title(title)
    st.markdown(f'<p class="fc-sub">{sub}</p>', unsafe_allow_html=True)


def usd(x: float, digits: int = 0) -> str:
    return f"${x:,.{digits}f}"


def chart(c: alt.Chart, height: int = 320) -> None:
    st.altair_chart(
        c.properties(height=height)
        .configure_axis(labelColor="#5B6878", titleColor="#5B6878", gridColor="#E8ECF0")
        .configure_view(strokeWidth=0)
        .configure_legend(orient="top", title=None, labelColor="#1B2430"),
        use_container_width=True,
    )


MONEY = st.column_config.NumberColumn(format="$%,.2f")


# ---------------------------------------------------------------- pages


def overview() -> None:
    header("Overview", "AWS cost per customer site, driven by sensors and people tracked.")
    ds, uc, sv, tg, bt = (report(n) for n in ("dataset", "unit_cost", "savings", "tag_coverage", "backtest"))
    last = pd.DataFrame(uc["last_month_by_site"])
    per_1k = last["cost"].sum() / last["people_tracked"].sum() * 1000
    best = min((r for r in bt["results"] if r["footfall"] == "planned"), key=lambda r: r["smape"])
    c = st.columns(5)
    c[0].metric("Cost, last 30 days", usd(sv["monthly_cost_last_30d"]), border=True)
    c[1].metric(
        "Live sites", ds["sites_live"], f"+{ds['sites_planned']} planned", delta_color="off", delta_arrow="off", border=True
    )
    c[2].metric(f"Cost per 1,000 people, {uc['last_month']}", usd(per_1k, 2), border=True)
    c[3].metric(
        "Forecast error, sMAPE",
        f"{best['smape']:.2%}",
        best["model"],
        delta_color="off",
        delta_arrow="off",
        border=True,
    )
    c[4].metric(
        "Savings found",
        usd(sv["monthly_saving_total"]),
        f"{sv['monthly_saving_total'] / sv['monthly_cost_last_30d']:.1%} of monthly cost",
        delta_color="off",
        delta_arrow="off",
        border=True,
    )

    hist = q(
        "select strftime(date_trunc('month', day), '%Y-%m') as month, kind, sum(cost) as cost "
        "from gold.fct_site_daily group by 1, 2 order by 1"
    )
    fm = report("forecast_monthly")
    fc = pd.DataFrame(fm["sites"]).T.sum().rename("cost").rename_axis("month").reset_index()
    with st.container(border=True):
        st.subheader("Monthly cost and the next 12 months")
        bars = (
            alt.Chart(hist)
            .mark_bar()
            .encode(
                x=alt.X("month:O", title=None),
                y=alt.Y("cost:Q", title="USD per month", stack=True),
                color=alt.Color("kind:N", scale=KIND_COLORS),
                tooltip=["month", "kind", alt.Tooltip("cost:Q", format="$,.0f")],
            )
        )
        line = (
            alt.Chart(fc)
            .mark_line(point=alt.OverlayMarkDef(color=ORANGE), strokeDash=[5, 4], color=ORANGE)
            .encode(x="month:O", y="cost:Q", tooltip=["month", alt.Tooltip("cost:Q", format="$,.0f")])
        )
        chart(bars + line, 330)
        st.caption(
            f"Bars: allocated cost by site kind. Dashed: {fm['model']} forecast summed over all sites, "
            "including planned ones from their go-live."
        )

    left, right = st.columns([3, 2])
    with left, st.container(border=True):
        st.subheader(f"Sites, {uc['last_month']}")
        sites = q("select site, customer from silver.stg_sites where not planned")
        tbl = last.merge(sites, on="site")[
            ["site", "kind", "customer", "sensors", "cost", "people_tracked", "cost_per_1k_people"]
        ]
        st.dataframe(
            tbl.sort_values("cost", ascending=False),
            hide_index=True,
            use_container_width=True,
            column_config={
                "cost": MONEY,
                "cost_per_1k_people": st.column_config.NumberColumn("per 1k people", format="$%.2f"),
                "people_tracked": st.column_config.NumberColumn("people", format="%,d"),
            },
        )
    with right, st.container(border=True):
        st.subheader("Tag coverage")
        for key, now in tg["coverage_last_month"].items():
            was = tg["coverage_first_month"][key]
            st.progress(now, text=f"**{key}** {now:.2%} (was {was:.2%} in {tg['first_month']})")
        st.caption("Share of cost carrying each tag. Untagged cost is allocated by EKS split, name or sensors.")


def site_forecast() -> None:
    sites = q("select site from silver.stg_sites where not planned order by 1")["site"].tolist()
    site = st.sidebar.selectbox("Site", sites, index=0)
    header(f"Site forecast · {site}", "Allocated daily cost, the 90-day driver forecast and its band, anomaly days.")
    hist = q(
        f"select day, cost, people_tracked from gold.fct_site_daily where site = '{site}' and day > date '2026-01-01' "
        "order by day"
    )
    fc = q(f"select day, yhat, lo, hi from ml.forecast_daily where site = '{site}'")
    exp = q(f"select day, exp, flag from ml.expected_cost where site = '{site}'")
    last30 = hist.tail(30)
    c = st.columns(4)
    c[0].metric("Cost, last 30 days", usd(last30["cost"].sum()), border=True)
    c[1].metric("People tracked, last 30 days", f"{last30['people_tracked'].sum():,.0f}", border=True)
    c[2].metric("Cost per 1,000 people", usd(last30["cost"].sum() / last30["people_tracked"].sum() * 1000, 2), border=True)
    c[3].metric("Forecast, next 90 days", usd(fc["yhat"].sum()), border=True)

    with st.container(border=True):
        base = (
            alt.Chart(hist)
            .mark_line(color=INK)
            .encode(
                x=alt.X("day:T", title=None),
                y=alt.Y("cost:Q", title="USD per day", scale=alt.Scale(zero=False)),
                tooltip=[alt.Tooltip("day:T"), alt.Tooltip("cost:Q", format="$,.2f")],
            )
        )
        band = alt.Chart(fc).mark_area(opacity=0.18, color=ORANGE).encode(x="day:T", y="lo:Q", y2="hi:Q")
        line = alt.Chart(fc).mark_line(color=ORANGE, strokeDash=[5, 4]).encode(x="day:T", y="yhat:Q")
        flags = (
            alt.Chart(exp[exp["flag"]].merge(hist, on="day"))
            .mark_point(color=RED, size=70, filled=True)
            .encode(x="day:T", y="cost:Q", tooltip=[alt.Tooltip("day:T"), alt.Tooltip("cost:Q", format="$,.2f")])
        )
        chart(band + base + line + flags, 340)
        st.caption("Dark: allocated daily cost. Orange: 90-day driver forecast with its backtest band. Red: anomaly days.")

    mix = q(
        "select environment, team, sum(yhat) as next_90d_usd from ml.forecast_env_team "
        f"where site = '{site}' group by 1, 2 order by 3 desc"
    )
    left, right = st.columns([3, 2])
    with left, st.container(border=True):
        st.subheader("Next 90 days by team and environment")
        chart(
            alt.Chart(mix)
            .mark_bar()
            .encode(
                y=alt.Y("team:N", sort="-x", title=None),
                x=alt.X("next_90d_usd:Q", title="USD"),
                color=alt.Color("environment:N", scale=alt.Scale(range=[INK, ORANGE, GREY, BLUE])),
                tooltip=["team", "environment", alt.Tooltip("next_90d_usd:Q", format="$,.0f")],
            ),
            260,
        )
    with right, st.container(border=True):
        st.subheader("Table")
        st.dataframe(mix, hide_index=True, use_container_width=True, column_config={"next_90d_usd": MONEY})


def new_site() -> None:
    header("New site", "A P10 / P50 / P90 monthly cost range for a site that has no history yet.")
    left, right = st.columns([1, 2.4])
    with left, st.form("new"):
        kind = st.radio("Kind", ["airport", "station"], horizontal=True)
        sensors = st.number_input("Sensors", 10, 2000, 150)
        people = st.number_input("People per year", 100_000, 100_000_000, 11_000_000, step=500_000)
        go = st.date_input("Go-live", pd.Timestamp("2026-09-07"))
        st.form_submit_button("Estimate", type="primary", use_container_width=True)
    fits, cal = estimator()
    rows = pd.DataFrame(estimate.estimate(cfg, fits, cal, kind=kind, sensors=sensors, yearly_people=people, go_live=str(go)))
    v = report("new_site_estimate")["validation"]
    with right:
        full = rows.iloc[-1]
        c = st.columns(3)
        for col, k in zip(c, ("p10", "p50", "p90"), strict=True):
            col.metric(f"{k.upper()}, {full['month']}", usd(full[k]), border=True)
        with st.container(border=True):
            chart(
                alt.Chart(rows)
                .mark_area(opacity=0.2, color=ORANGE)
                .encode(x=alt.X("month:O", title=None), y="p10:Q", y2="p90:Q")
                + alt.Chart(rows)
                .mark_line(point=alt.OverlayMarkDef(color=INK), color=INK)
                .encode(x="month:O", y=alt.Y("p50:Q", title="USD per month"), tooltip=["month", "p10", "p50", "p90"]),
                280,
            )
            st.caption(
                f"Leave-one-site-out: the actual month fell inside P10-P90 in {v['p10_p90_coverage']:.0%} of "
                f"{v['site_months']} site-months; P50 error {v['p50_mape']:.1%}."
            )
    st.dataframe(rows, hide_index=True, use_container_width=True, column_config={k: MONEY for k in ("p10", "p50", "p90")})


def unit_cost() -> None:
    header("Unit cost", "What one site costs per 1,000 people tracked and per sensor, month by month.")
    u = report("unit_cost")
    kinds = st.sidebar.multiselect("Site kind", ["airport", "station"], default=["airport", "station"])
    measure = st.segmented_control("Measure", ["per 1,000 people", "per sensor"], default="per 1,000 people")
    col = "cost_per_sensor" if measure == "per sensor" else "cost_per_1k_people"
    m = pd.DataFrame(u["monthly"])
    m = m[(m["days_live"] >= 28) & m["kind"].isin(kinds)]
    with st.container(border=True):
        chart(
            alt.Chart(m)
            .mark_line(point=alt.OverlayMarkDef(size=25))
            .encode(
                x=alt.X("month:O", title=None),
                y=alt.Y(f"{col}:Q", title=f"USD {measure or 'per 1,000 people'}"),
                color=alt.Color("site:N", legend=alt.Legend(columns=8)),
                strokeDash=alt.StrokeDash("kind:N"),
                tooltip=["site", "month", alt.Tooltip(f"{col}:Q", format="$,.2f")],
            ),
            380,
        )
        st.caption("Months with at least 28 live days. Solid: airports. Dashed: stations.")
    last = pd.DataFrame(u["last_month_by_site"])
    st.subheader(f"By site, {u['last_month']}")
    st.dataframe(
        last[last["kind"].isin(kinds)].sort_values("cost_per_1k_people"),
        hide_index=True,
        use_container_width=True,
        column_config={
            "cost": MONEY,
            "cost_per_1k_people": st.column_config.NumberColumn("per 1k people", format="$%.2f"),
            "cost_per_sensor": st.column_config.NumberColumn("per sensor", format="$%.2f"),
            "people_tracked": st.column_config.NumberColumn("people", format="%,d"),
        },
    )


def anomalies() -> None:
    header("Anomalies", "Cost the drivers do not explain, with the service, tag and resource behind it.")
    a = report("anomalies")
    names = {"driver": "Driver detector", "seasonal_naive": "Seasonal naive (baseline)"}
    for col, kind in zip(st.columns(2), names, strict=True):
        d = a["detectors"][kind]
        col.metric(
            names[kind],
            f"{d['true_incidents']} / {d['incidents']} true",
            f"{d['false_alarms']} false alarms",
            delta_color="inverse",
            border=True,
        )
    inc = pd.DataFrame(a["incidents_driver"])
    if inc.empty:
        st.info("No incidents.")
        return
    st.subheader("Incidents found by the driver detector")
    for _, r in inc.iterrows():
        with st.container(border=True):
            left, mid, right = st.columns([1.1, 3, 1])
            left.markdown(f"**{r['site']}**  \n{r['start']} · {r['days']} days")
            mid.markdown(f"{r['main_cause']}  \n`{r['top_resource']}`")
            right.metric(
                "Excess", usd(r["excess"]), f"{r['group_share']:.0%} in one group", delta_color="off", delta_arrow="off"
            )


def pr_cost() -> None:
    header("PR cost check", "What an OpenTofu change adds per month, and over 12 months of forecast growth.")
    p = report("pr_cost_example")
    st.caption("The example change onboards apt-07 and raises the perception node group from 92 to 99 nodes.")
    c = st.columns(4)
    c[0].metric("Monthly, today", usd(p["monthly_today"], 2), border=True)
    c[1].metric("12 months, flat", usd(p["flat_12m"], 2), border=True)
    c[2].metric(
        "12 months, with growth",
        usd(p["added_12m"], 2),
        f"{p['added_12m'] / p['flat_12m'] - 1:+.1%} vs flat",
        delta_color="inverse",
        border=True,
    )
    c[3].metric(
        "Limit, 12 months",
        usd(p["limit_12m"]),
        "under the limit" if p["ok"] else "above the limit",
        delta_color="normal" if p["ok"] else "inverse",
        delta_arrow="off",
        border=True,
    )
    months = pd.DataFrame({"month": p["months"], "cost": p["by_month"]})
    with st.container(border=True):
        bars = (
            alt.Chart(months)
            .mark_bar(color=ORANGE)
            .encode(
                x=alt.X("month:O", title=None),
                y=alt.Y("cost:Q", title="USD per month"),
                tooltip=["month", alt.Tooltip("cost:Q", format="$,.2f")],
            )
        )
        flat = (
            alt.Chart(pd.DataFrame({"y": [p["monthly_today"]]}))
            .mark_rule(color=INK, strokeDash=[5, 4], size=2)
            .encode(y="y:Q")
        )
        chart(bars + flat, 260)
        st.caption(f"Bars: added cost per month with {p['growth_model']} growth. Dashed: the same change with no growth.")
    res = pd.DataFrame(p["resources"])[["address", "actions", "monthly", "scaling", "basis"]]
    res["actions"] = res["actions"].map(lambda a: ", ".join(a) if isinstance(a, list) else a)
    st.dataframe(res, hide_index=True, use_container_width=True, column_config={"monthly": MONEY})


def savings() -> None:
    header("Savings", "Right-sizing, S3 lifecycle, a Savings Plan and idle resources, priced per month.")
    s = report("savings")
    by = pd.DataFrame(s["by_kind"])
    c = st.columns(len(by) + 1)
    c[0].metric(
        "Monthly saving found",
        usd(s["monthly_saving_total"]),
        f"of {usd(s['monthly_cost_last_30d'])} per month",
        delta_color="off",
        delta_arrow="off",
        border=True,
    )
    for col, (_, r) in zip(c[1:], by.iterrows(), strict=True):
        col.metric(
            r["kind"].replace("_", " "),
            usd(r["monthly_saving"]),
            f"{r['items']} items",
            delta_color="off",
            delta_arrow="off",
            border=True,
        )
    kinds = st.sidebar.multiselect("Saving kind", by["kind"].tolist(), default=by["kind"].tolist())
    items = pd.DataFrame(s["items"]).drop(columns=["covered"], errors="ignore")
    st.dataframe(
        items[items["kind"].isin(kinds)].sort_values("monthly_saving", ascending=False),
        hide_index=True,
        use_container_width=True,
        column_config={"monthly_saving": MONEY},
    )
    st.caption("The Savings Plan and right-size items overlap: resizing first lowers what the plan should cover.")


def tags() -> None:
    header("Tags", "How much cost carries each required tag, and how the rest is allocated.")
    t = report("tag_coverage")
    c = st.columns(len(t["coverage_last_month"]))
    for col, (key, now) in zip(c, t["coverage_last_month"].items(), strict=True):
        was = t["coverage_first_month"][key]
        col.metric(
            f"{key}, {t['last_month']}", f"{now:.2%}", f"{(now - was) * 100:+.2f} pts since {t['first_month']}", border=True
        )
    cov = pd.DataFrame(t["monthly"])
    with st.container(border=True):
        chart(
            alt.Chart(cov)
            .mark_line(point=alt.OverlayMarkDef(size=25))
            .encode(
                x=alt.X("month:O", title=None),
                y=alt.Y("coverage:Q", scale=alt.Scale(domain=[0.85, 1]), axis=alt.Axis(format="%"), title="Cost tagged"),
                color=alt.Color("tag_key:N", scale=alt.Scale(range=[INK, ORANGE, BLUE, GREY])),
                tooltip=["month", "tag_key", alt.Tooltip("coverage:Q", format=".2%")],
            ),
            300,
        )
    left, right = st.columns([1.2, 2])
    with left:
        st.subheader("Allocation, last month")
        st.dataframe(
            pd.DataFrame(t["allocation_last_month"]).drop(columns=["month"]),
            hide_index=True,
            use_container_width=True,
            column_config={"cost": MONEY, "share": st.column_config.NumberColumn(format="percent")},
        )
    with right:
        st.subheader("Untagged resources, last 30 days")
        st.dataframe(
            pd.DataFrame(t["untagged_resources_30d"]),
            hide_index=True,
            use_container_width=True,
            column_config={"cost_30d": MONEY},
        )


# ---------------------------------------------------------------- navigation

st.logo(str(WORDMARK), size="large", icon_image=str(LOGO))
nav = st.navigation(
    {
        "": [st.Page(overview, title="Overview", icon=":material/dashboard:", default=True)],
        "Forecast": [
            st.Page(site_forecast, title="Site forecast", icon=":material/trending_up:", url_path="forecast"),
            st.Page(new_site, title="New site", icon=":material/add_location_alt:", url_path="new-site"),
            st.Page(unit_cost, title="Unit cost", icon=":material/groups:", url_path="unit-cost"),
        ],
        "Cost control": [
            st.Page(anomalies, title="Anomalies", icon=":material/warning:", url_path="anomalies"),
            st.Page(pr_cost, title="PR cost check", icon=":material/merge:", url_path="pr-cost"),
            st.Page(savings, title="Savings", icon=":material/savings:", url_path="savings"),
            st.Page(tags, title="Tags", icon=":material/sell:", url_path="tags"),
        ],
    }
)
with st.sidebar:
    st.caption("Driver-based AWS cost per customer site")
nav.run()
with st.sidebar:
    ds = report("dataset")
    st.divider()
    st.caption(
        f"Demo data generated in {ds['format'].upper()} format, {ds['first_day'][:10]} to {ds['last_day'][:10]}: "
        f"{ds['sites_live']} live sites, {ds['accounts']} accounts."
    )
