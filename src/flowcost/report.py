"""Small JSON reports read by the API, the dashboard, the PR cost check and the README."""

from __future__ import annotations

import json

from . import warehouse


def unit_cost(cfg) -> dict:
    df = warehouse.read(
        cfg,
        """
        select strftime(month, '%Y-%m') as month, site, kind, days_live, round(cost, 2) as cost, people_tracked,
               round(sensors, 1) as sensors, round(cost_per_1k_people, 4) as cost_per_1k_people, round(cost_per_sensor, 2) as cost_per_sensor
        from gold.fct_unit_cost_monthly order by month, site""",
    )
    last = df["month"].max()
    full = df[df["month"] == last]
    return {
        "last_month": last,
        "last_month_by_site": full.sort_values("cost_per_1k_people").to_dict(orient="records"),
        "monthly": df.to_dict(orient="records"),
    }


def tag_coverage(cfg) -> dict:
    cov = warehouse.read(
        cfg,
        "select strftime(month, '%Y-%m') as month, tag_key, round(coverage, 4) as coverage, round(total_cost - tagged_cost, 2) as untagged_cost from gold.rpt_tag_coverage order by 1, 2",
    )
    alloc = warehouse.read(
        cfg,
        "select strftime(month, '%Y-%m') as month, method, round(cost, 2) as cost, round(share, 4) as share from gold.rpt_allocation_coverage order by 1, 2",
    )
    untagged = warehouse.read(
        cfg,
        "select resource_id, account_name, product_code, missing, round(cost_30d, 2) as cost_30d from gold.rpt_untagged_resources",
    )
    first, last = cov["month"].min(), cov["month"].max()
    pick = lambda m: {r.tag_key: r.coverage for r in cov[cov.month == m].itertuples()}  # noqa: E731
    return {
        "first_month": first,
        "last_month": last,
        "coverage_first_month": pick(first),
        "coverage_last_month": pick(last),
        "allocation_last_month": alloc[alloc.month == last].to_dict(orient="records"),
        "untagged_resources_30d": untagged.assign(missing=untagged["missing"].map(list)).to_dict(orient="records"),
        "monthly": cov.to_dict(orient="records"),
    }


def service_per_site(cfg) -> dict:
    """Median monthly cost of each usage-based service per site, last 3 full months: prices usage-based PR resources."""
    df = warehouse.read(
        cfg,
        """
        with m as (
            select date_trunc('month', day) as month, site, product_code, sum(cost) as cost, count(distinct day) as n
            from gold.fct_cost_allocated where method in ('tag', 'resource_name') group by 1, 2, 3
        ), full_months as (
            select * from m where n = day(last_day(month))
        )
        select product_code, median(cost) as median_monthly, count(*) as site_months
        from full_months where month >= (select max(month) from full_months) - interval 2 month
        group by 1 order by 1""",
    )
    return {
        r.product_code: {"median_monthly_per_site": round(r.median_monthly, 2), "site_months": int(r.site_months)}
        for r in df.itertuples()
    }


def k8s(cfg) -> dict:
    df = warehouse.read(
        cfg,
        """
        select namespace, round(sum(allocated_cost), 2) as cost_30d, round(avg(nodes), 1) as avg_nodes
        from gold.fct_k8s_namespace_daily where day > (select max(day) from gold.fct_k8s_namespace_daily) - interval 30 day
        group by 1 order by 2 desc""",
    )
    return {"cluster": "prod-euw3", "namespaces": df.to_dict(orient="records")}


def dataset(cfg) -> dict:
    d = warehouse.read(
        cfg,
        """
        select min(day) as first_day, max(day) as last_day, count(*) as rows, count(distinct resource_id) as resources,
               round(sum(cost), 2) as cost, count(distinct account_id) as accounts
        from silver.stg_line_items where line_item_type = 'Usage'""",
    ).iloc[0]
    s = warehouse.read(
        cfg, "select count(*) as n, sum(case when planned then 0 else 1 end) as live from silver.stg_sites"
    ).iloc[0]
    return {
        "first_day": str(d.first_day),
        "last_day": str(d.last_day),
        "usage_line_items": int(d.rows),
        "resources": int(d.resources),
        "usage_cost_usd": float(d.cost),
        "accounts": int(d.accounts),
        "sites_live": int(s.live),
        "sites_planned": int(s.n - s.live),
        "format": cfg["source"].get("format", "cur2"),
    }


def run(cfg) -> dict:
    cfg.reports.mkdir(parents=True, exist_ok=True)
    out = {
        "unit_cost": unit_cost(cfg),
        "tag_coverage": tag_coverage(cfg),
        "service_per_site": service_per_site(cfg),
        "k8s_allocation": k8s(cfg),
        "dataset": dataset(cfg),
    }
    for name, body in out.items():
        (cfg.reports / f"{name}.json").write_text(json.dumps(body, indent=2, default=str))
    return {k: "ok" for k in out}
