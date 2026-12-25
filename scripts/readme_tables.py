"""Write the README result tables from reports/*.json, so every number there comes from a run.

    make demo
    uv run python scripts/readme_tables.py          # rewrites the blocks in README.md
    uv run python scripts/readme_tables.py --check  # exit 1 if README.md is out of date

Each table sits between `<!-- table:NAME -->` and `<!-- /table:NAME -->` in README.md.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REPORTS = ROOT / "reports"
README = ROOT / "README.md"


def load(name: str):
    return json.loads((REPORTS / name).read_text())


def pct(x: float) -> str:
    return f"{100 * x:.2f} %"


def usd(x: float) -> str:
    return f"${x:,.2f}"


def bold_min(values: list[float], fmt) -> list[str]:
    best = min(values)
    return [f"**{fmt(v)}**" if v == best else fmt(v) for v in values]


def table(head: list[str], rows: list[list[str]], align: list[str] | None = None) -> str:
    align = align or ["---"] * len(head)
    lines = ["| " + " | ".join(head) + " |", "|" + "|".join(align) + "|"]
    lines += ["| " + " | ".join(r) + " |" for r in rows]
    return "\n".join(lines)


def backtest() -> str:
    b = load("backtest.json")
    planned = [r for r in b["results"] if r["footfall"] == "planned"]
    cols = {k: bold_min([r[k] for r in planned], pct) for k in ("mape", "smape", "period_error")}
    rows = [[f"`{r['model']}`", cols["mape"][i], cols["smape"][i], cols["period_error"][i]] for i, r in enumerate(planned)]
    main = table(["Model", "MAPE", "sMAPE", "28-day total error"], rows, ["---", "---:", "---:", "---:"])
    oracle = [r for r in b["results"] if r["footfall"] == "actual"]
    rows = [[f"`{r['model']}`", pct(r["mape"]), pct(r["smape"]), pct(r["period_error"])] for r in oracle]
    upper = table(["Model, actual footfall", "MAPE", "sMAPE", "28-day total error"], rows, ["---", "---:", "---:", "---:"])
    return main + "\n\nUpper bound, with the recorded footfall (not known at forecast time):\n\n" + upper


def by_kind() -> str:
    k = load("backtest_by_kind.json")
    models = list(k)
    air = bold_min([k[m]["airport"] for m in models], pct)
    stn = bold_min([k[m]["station"] for m in models], pct)
    rows = [[f"`{m}`", air[i], stn[i]] for i, m in enumerate(models)]
    return table(["Model, planned footfall", "Airports sMAPE", "Stations sMAPE"], rows, ["---", "---:", "---:"])


def estimate() -> str:
    v = load("new_site_estimate.json")["validation"]
    lo = min(v["by_site"], key=lambda r: r["coverage"])
    hi = max(v["by_site"], key=lambda r: r["coverage"])
    rows = [
        ["Site-months scored (leave one site out)", f"{v['site_months']} over {v['sites']} sites"],
        ["Share inside the calibrated P10-P90 band (target 80 %)", pct(v["p10_p90_coverage"])],
        ["Same, raw quantile regression before calibration", pct(v["raw_quantreg_coverage"])],
        ["Below P10 / above P90", f"{pct(v['below_p10'])} / {pct(v['above_p90'])}"],
        [
            "Coverage per site, lowest / highest",
            f"{pct(lo['coverage'])} (`{lo['site']}`) / {pct(hi['coverage'])} (`{hi['site']}`)",
        ],
        ["P50 error (MAPE)", f"**{pct(v['p50_mape'])}**"],
        ["Baseline: fleet cost per sensor x sensors (MAPE)", pct(v["baseline_per_sensor_mape"])],
    ]
    return table(["Check", "Value"], rows, ["---", "---:"])


def planned_sites() -> str:
    e = load("new_site_estimate.json")["planned_sites"]
    rows = []
    for site, s in e.items():
        m = s["months"]
        rows.append(
            [
                f"`{site}`",
                s["kind"],
                str(s["sensors"]),
                s["go_live"],
                f"{usd(sum(x['p10'] for x in m))} / **{usd(sum(x['p50'] for x in m))}** / {usd(sum(x['p90'] for x in m))}",
            ]
        )
    return table(
        ["Planned site", "Kind", "Sensors", "Go-live", "First 12 full months, P10 / P50 / P90"],
        rows,
        ["---", "---", "---:", "---", "---:"],
    )


def anomalies() -> str:
    a = load("anomalies.json")
    d = a["detectors"]
    names = list(d)
    prec = [d[n]["precision"] for n in names]
    rows = []
    for n in names:
        x = d[n]
        p = f"**{x['precision']:.2f}**" if x["precision"] == max(prec) else f"{x['precision']:.2f}"
        rows.append(
            [
                f"`{n}`",
                str(x["incidents"]),
                f"{x['true_incidents']} / {len(a['injected'])}",
                str(x["false_alarms"]),
                str(x["false_alarms_explained_by_driver"]),
                p,
                f"{x['recall']:.2f}",
            ]
        )
    return table(
        ["Detector", "Incidents raised", "Injected found", "False alarms", "of which footfall moves", "Precision", "Recall"],
        rows,
        ["---", "---:", "---:", "---:", "---:", "---:", "---:"],
    )


def incidents() -> str:
    a = load("anomalies.json")
    rows = [
        [
            f"`{i['matches']}`",
            f"`{i['site']}`",
            i["start"],
            str(i["days"]),
            usd(i["excess"]),
            i["main_cause"].replace("|", "/"),
        ]
        for i in sorted(a["incidents_driver"], key=lambda i: i["start"])
    ]
    return table(
        ["Injected", "Site", "Start", "Days", "Excess", "Explanation FlowCost gives"],
        rows,
        ["---", "---", "---", "---:", "---:", "---"],
    )


def savings() -> str:
    s = load("savings.json")
    rows = [
        [k["kind"].replace("_", " "), str(k["items"]), usd(k["monthly_saving"])]
        for k in sorted(s["by_kind"], key=lambda k: -k["monthly_saving"])
    ]
    rows.append(["**Total**", str(sum(k["items"] for k in s["by_kind"])), f"**{usd(s['monthly_saving_total'])}**"])
    return table(["Kind", "Items", "Saving per month"], rows, ["---", "---:", "---:"]) + (
        f"\n\nLast 30 days of cost: {usd(s['monthly_cost_last_30d'])}."
    )


def tags() -> str:
    t = load("tag_coverage.json")
    rows = [
        [f"`{k}`", pct(t["coverage_first_month"][k]), pct(t["coverage_last_month"][k])] for k in t["coverage_last_month"]
    ]
    return table(["Tag", t["first_month"], t["last_month"]], rows, ["---", "---:", "---:"])


def unit_cost() -> str:
    u = load("unit_cost.json")
    rows = [
        [
            f"`{r['site']}`",
            r["kind"],
            usd(r["cost"]),
            f"{r['people_tracked'] / 1e6:.2f} M",
            f"${r['cost_per_1k_people']:.2f}",
            f"${r['cost_per_sensor']:.2f}",
        ]
        for r in u["last_month_by_site"]
    ]
    return table(
        ["Site", "Kind", "Cost", "People tracked", "Per 1,000 people", "Per sensor"],
        rows,
        ["---", "---", "---:", "---:", "---:", "---:"],
    )


def pr_cost() -> str:
    p = load("pr_cost_example.json")
    rows = [
        ["Monthly cost the change adds today", usd(p["monthly_today"])],
        ["Next 12 months, flat", usd(p["flat_12m"])],
        ["Next 12 months, with forecast site growth", f"**{usd(p['added_12m'])}**"],
        ["Limit over 12 months", usd(p["limit_12m"])],
        ["Result without the `cost-approved` label", "pass" if p["ok"] else "fail"],
    ]
    return table(["", "Value"], rows, ["---", "---:"])


def allocation() -> str:
    t = load("tag_coverage.json")
    when = {
        "eks_split": "EKS split rows: the namespace is the site",
        "tag": "the resource has a `site` tag",
        "resource_name": "no tag, but the name matches `flowcost-<site>-*`",
        "shared_by_sensors": "everything else: shared by the sensors live that day",
    }
    share = {r["method"]: r["share"] for r in t["allocation_last_month"]}
    month = t["allocation_last_month"][0]["month"]
    rows = [[f"`{m}`", w, pct(share.get(m, 0.0))] for m, w in when.items()]
    return table(["Method", "When", f"Share of {month}"], rows, ["---", "---", "---:"])


def dataset() -> str:
    d = load("dataset.json")
    return (
        f"Demo dataset: {d['first_day'][:10]} to {d['last_day'][:10]}, {d['usage_line_items']:,} usage line items, "
        f"{d['resources']} resources, {d['accounts']} accounts, {d['sites_live']} live sites, "
        f"{usd(d['usage_cost_usd'])} of usage cost, format `{d['format']}`."
    )


BLOCKS = {
    "backtest": backtest,
    "by_kind": by_kind,
    "estimate": estimate,
    "planned_sites": planned_sites,
    "anomalies": anomalies,
    "incidents": incidents,
    "savings": savings,
    "tags": tags,
    "unit_cost": unit_cost,
    "pr_cost": pr_cost,
    "dataset": dataset,
    "allocation": allocation,
}


def render(text: str) -> str:
    for name, fn in BLOCKS.items():
        pattern = re.compile(rf"(<!-- table:{name} -->\n).*?(<!-- /table:{name} -->)", re.S)
        if not pattern.search(text):
            continue
        text = pattern.sub(lambda m, fn=fn: m.group(1) + fn() + "\n" + m.group(2), text)
    return text


def main() -> int:
    old = README.read_text()
    new = render(old)
    if "--check" in sys.argv:
        if new != old:
            print("README.md tables are out of date: run scripts/readme_tables.py")
            return 1
        return 0
    README.write_text(new)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
