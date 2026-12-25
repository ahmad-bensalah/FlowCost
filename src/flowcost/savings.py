"""Savings found in the last 30 days of data, priced with the public eu-west-3 rates in the seed.

- idle        : dev / staging instances whose daily p95 CPU stayed under idle_cpu_pct for 14 days,
                and public IPv4 addresses billed as IdleAddress. Saving = their monthly cost.
- right-size  : other non-EKS instances with 14-day p95 CPU under rightsize_cpu_pct: one size down
                in the same family. Saving = rate difference x 730 h.
- s3_lifecycle: buckets with all data in S3 Standard. With no deletes, the data older than N days
                today is the bucket size N days ago, so moving it to Standard-IA after
                ia_after_days and Glacier Instant Retrieval after gir_after_days saves
                GB x (rate difference). Transition request fees are not counted.
- savings_plan: a Compute Savings Plan (1 year, No Upfront) sized on sp_coverage x the lowest
                daily On-Demand EC2 usage of each instance type in the last 30 days.
All figures are USD per month (730 hours, 30.4 days).
"""

from __future__ import annotations

import json

import pandas as pd

from . import warehouse

HOURS = 730.0
DOWN = {"2xlarge": "xlarge", "xlarge": "large", "large": "medium"}


def _od(cfg, usage_type: str) -> float | None:
    return cfg.prices["on_demand"]["AmazonEC2"].get(usage_type, {}).get("rate")


def run(cfg) -> dict:
    s = cfg["savings"]
    last = warehouse.read(cfg, "select max(day) d from silver.stg_usage")["d"][0]
    ec2 = warehouse.read(
        cfg,
        f"""
        select resource_id, any_value(account_name) account, any_value(usage_type) usage_type,
               any_value(tag_environment) env, any_value(tag_team) team, any_value(tag_site) site,
               sum(cost) / count(distinct day) * 30.4 as monthly_cost, count(distinct day) as n_days
        from silver.stg_usage
        where product_code = 'AmazonEC2' and usage_type like '%BoxUsage%' and split_parent is null
          and day > date '{last}' - interval 30 day
        group by 1""",
    )
    cpu = warehouse.read(
        cfg,
        f"""
        select resource_id, any_value(role) role, quantile_cont(cpu_p95, 0.5) as cpu_p95_14d
        from silver.stg_cpu where day > date '{last}' - interval 14 day group by 1""",
    )
    ec2 = ec2.merge(cpu, on="resource_id", how="left")
    ec2 = ec2[ec2["n_days"] >= 14]  # still running in the last two weeks
    items = []
    for r in ec2.itertuples():
        if r.role == "eks-node" or pd.isna(r.cpu_p95_14d):
            continue
        itype = r.usage_type.split(":", 1)[1]
        if r.env in ("dev", "staging", None) and r.cpu_p95_14d < s["idle_cpu_pct"]:
            items.append(
                {
                    "kind": "idle",
                    "resource_id": r.resource_id,
                    "account": r.account,
                    "detail": f"{itype}, p95 CPU {r.cpu_p95_14d:.1f}% over 14 days: stop or schedule",
                    "env": r.env,
                    "team": r.team,
                    "site": r.site,
                    "monthly_saving": round(r.monthly_cost, 2),
                }
            )
        elif r.cpu_p95_14d < s["rightsize_cpu_pct"]:
            fam, size = itype.split(".")
            if size in DOWN:
                new = f"{fam}.{DOWN[size]}"
                now, down = _od(cfg, r.usage_type), _od(cfg, f"EUW3-BoxUsage:{new}")
                if now and down:
                    items.append(
                        {
                            "kind": "right-size",
                            "resource_id": r.resource_id,
                            "account": r.account,
                            "detail": f"{itype} -> {new}, p95 CPU {r.cpu_p95_14d:.1f}%",
                            "env": r.env,
                            "team": r.team,
                            "site": r.site,
                            "monthly_saving": round((now - down) * HOURS, 2),
                        }
                    )

    ips = warehouse.read(
        cfg,
        f"""
        select resource_id, any_value(account_name) account, sum(cost) / count(distinct day) * 30.4 as monthly
        from silver.stg_usage where usage_type like '%PublicIPv4:IdleAddress' and day > date '{last}' - interval 30 day
        group by 1""",
    )
    for r in ips.itertuples():
        items.append(
            {
                "kind": "idle",
                "resource_id": r.resource_id,
                "account": r.account,
                "detail": "public IPv4 address not attached: release",
                "env": None,
                "team": None,
                "site": None,
                "monthly_saving": round(r.monthly, 2),
            }
        )

    od = cfg.prices["on_demand"]["AmazonS3"]
    std, sia, gir = (od[f"EUW3-TimedStorage-{x}ByteHrs"]["rate"] for x in ("", "SIA-", "GIR-"))
    s3 = warehouse.read(
        cfg,
        """
        select resource_id, day, sum(usage_amount * day(last_day(day))) as gb,
               bool_and(usage_type = 'EUW3-TimedStorage-ByteHrs') as standard_only
        from silver.stg_usage where product_code = 'AmazonS3' and usage_type like '%TimedStorage%'
        group by 1, 2""",
    )
    s3["day"] = pd.to_datetime(s3["day"])
    lastd = s3["day"].max()
    for bucket, g in s3.groupby("resource_id"):
        g = g.set_index("day").sort_index()
        recent = g[g.index > lastd - pd.Timedelta(days=30)]
        if not recent["standard_only"].all():
            continue
        gb_now = g["gb"].iloc[-1]
        at = lambda n: float(g["gb"].asof(lastd - pd.Timedelta(days=n)) or 0.0)  # noqa: B023,E731
        older_ia, older_gir = at(s["ia_after_days"]), at(s["gir_after_days"])
        saving = (older_ia - older_gir) * (std - sia) + older_gir * (std - gir)
        items.append(
            {
                "kind": "s3_lifecycle",
                "resource_id": bucket,
                "account": "data-prod",
                "detail": f"{gb_now:,.0f} GB all in Standard; {older_ia:,.0f} GB older than {s['ia_after_days']} days, "
                f"{older_gir:,.0f} GB older than {s['gir_after_days']} days",
                "env": "prod",
                "team": "data",
                "site": bucket.split("-")[1] + "-" + bucket.split("-")[2],
                "monthly_saving": round(saving, 2),
            }
        )

    hours = warehouse.read(
        cfg,
        f"""
        select usage_type, day, sum(usage_amount) as hours from silver.stg_usage
        where product_code = 'AmazonEC2' and usage_type like '%BoxUsage%' and split_parent is null
          and day > date '{last}' - interval 30 day group by 1, 2""",
    )
    floor = hours.groupby("usage_type")["hours"].min() * s["sp_coverage"]
    commit, sp_saving, covered = 0.0, 0.0, []
    for ut, h_day in floor.items():
        sp = cfg.prices["savings_plan"].get(ut)
        rate = _od(cfg, ut)
        if not sp or not rate or h_day <= 0:
            continue
        per_hour = h_day / 24
        commit += per_hour * sp["rate"]
        sp_saving += per_hour * HOURS * (rate - sp["rate"])
        covered.append(
            {"usage_type": ut, "instances_per_hour": round(per_hour, 2), "on_demand": rate, "sp_rate": sp["rate"]}
        )
    items.append(
        {
            "kind": "savings_plan",
            "resource_id": "Compute Savings Plans, 1 year, No Upfront",
            "account": "management",
            "detail": f"commit ${commit:.2f}/hour covering {s['sp_coverage']:.0%} of the lowest daily EC2 usage",
            "env": None,
            "team": None,
            "site": None,
            "monthly_saving": round(sp_saving, 2),
            "covered": covered,
        }
    )

    df = pd.DataFrame(items)
    df = df.astype(object).where(df.notna(), None)
    total = warehouse.read(
        cfg,
        f"select sum(cost) / 30 * 30.4 c from silver.stg_usage where day > date '{last}' - interval 30 day "
        "and split_parent is null",
    )["c"][0]
    out = {
        "as_of": str(last),
        "monthly_cost_last_30d": round(float(total), 2),
        "monthly_saving_total": round(float(df["monthly_saving"].astype(float).sum()), 2),
        "by_kind": df.astype({"monthly_saving": float})
        .groupby("kind")["monthly_saving"]
        .agg(["sum", "count"])
        .round(2)
        .reset_index()
        .rename(columns={"sum": "monthly_saving", "count": "items"})
        .to_dict(orient="records"),
        "items": df.sort_values("monthly_saving", ascending=False, key=lambda c: c.astype(float)).to_dict(orient="records"),
    }
    cfg.reports.mkdir(parents=True, exist_ok=True)
    (cfg.reports / "savings.json").write_text(json.dumps(out, indent=2, default=str))
    warehouse.write(cfg, "savings", df.drop(columns=["covered"], errors="ignore"))
    return out
