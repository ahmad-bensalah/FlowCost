"""Price an OpenTofu plan and project it over 12 months of forecast site growth.

Input: `tofu show -json plan.out`. For every resource the plan creates, updates or deletes:

1. monthly cost today = public eu-west-3 rate x 730 hours for hourly resources (instances,
   node groups, EKS clusters, Kinesis shards, public IPv4); for usage-based resources (S3
   buckets, log groups, ...) the median monthly cost per site of that service in the
   warehouse (reports/service_per_site.json). A delete counts negative.
2. each resource carries a `cost_scaling` tag: per_site, per_sensor, footfall or fixed
   (missing = fixed). Month m of the next 12 costs  monthly_today x growth[driver][m], with
   growth from reports/growth.json (forecast live sites, sensors, planned footfall).
3. the required tags are checked on every taggable resource the plan creates.

With a real backend the plan already holds the diff. Offline (no AWS account, no state) every
resource shows as "create", so the check takes two plans, the base branch and the PR head,
and diffs them by address: only in head = create, only in base = delete, in both with another
monthly cost = update (priced as the difference).

Exit status 1 when tags are missing, or when the 12-month added cost is above
[ci] max_added_12m_usd and the PR does not carry the cost-approved label
(FLOWCOST_COST_APPROVED=1). The Markdown goes to the PR comment.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

HOURS = 730.0
SCALING = {"per_site": "sites", "per_sensor": "sensors", "footfall": "people", "fixed": None}
USAGE_BASED = {
    "aws_s3_bucket": "AmazonS3",
    "aws_cloudwatch_log_group": "AmazonCloudWatch",
    "aws_lb": "AWSDataTransfer",
}
UNTAGGABLE_PREFIXES = ("aws_s3_bucket_", "aws_iam_policy_document", "aws_budgets_", "aws_organizations_policy_attachment")


def _tags(after: dict | None) -> dict:
    after = after or {}
    return {**(after.get("tags") or {}), **(after.get("tags_all") or {})}


def monthly_today(cfg, rc: dict, service_per_site: dict) -> tuple[float | None, str]:
    t = rc["type"]
    a = rc["change"].get("after") or rc["change"].get("before") or {}
    od = cfg.prices["on_demand"]

    def ec2(itype):
        r = od["AmazonEC2"].get(f"EUW3-BoxUsage:{itype}")
        return r["rate"] if r else None

    if t == "aws_instance":
        r = ec2(a.get("instance_type"))
        return (r * HOURS, f"{a.get('instance_type')} x 730 h") if r else (None, f"no rate for {a.get('instance_type')}")
    if t == "aws_eks_node_group":
        sc = (a.get("scaling_config") or [{}])[0]
        n = sc.get("desired_size", 0)
        itype = (a.get("instance_types") or ["m6i.large"])[0]
        r = ec2(itype)
        return (r * HOURS * n, f"{n} x {itype} x 730 h") if r else (None, f"no rate for {itype}")
    if t == "aws_eks_cluster":
        return od["AmazonEKS"]["EUW3-AmazonEKS-Hours:perCluster"]["rate"] * HOURS, "EKS cluster x 730 h"
    if t == "aws_kinesis_stream":
        n = a.get("shard_count") or 1
        return od["AmazonKinesis"]["EUW3-Storage-ShardHour"][
            "rate"
        ] * HOURS * n, f"{n} shards x 730 h (PUT units not counted)"
    if t in ("aws_eip", "aws_nat_gateway"):
        return od["AmazonVPC"]["EUW3-PublicIPv4:InUseAddress"]["rate"] * HOURS, "public IPv4 x 730 h"
    if t in USAGE_BASED:
        svc = USAGE_BASED[t]
        m = service_per_site.get(svc)
        if m:
            return m["median_monthly_per_site"], f"median {svc} per site ({m['site_months']} site-months)"
        return None, "usage-based, no history"
    return 0.0, "no direct charge"


def diff(base: dict, head: dict) -> dict:
    """Synthetic plan of what head changes relative to base (both planned from empty state)."""

    def index(p):
        return {rc["address"]: rc for rc in p.get("resource_changes", []) if rc.get("mode") != "data"}

    b, h = index(base), index(head)
    out = []
    for addr in sorted(set(b) | set(h)):
        if addr not in b:
            out.append(h[addr])
        elif addr not in h:
            rc = dict(b[addr])
            rc["change"] = {"actions": ["delete"], "before": b[addr]["change"].get("after"), "after": None}
            out.append(rc)
        elif b[addr]["change"].get("after") != h[addr]["change"].get("after"):
            rc = dict(h[addr])
            rc["change"] = {
                "actions": ["update"],
                "before": b[addr]["change"].get("after"),
                "after": h[addr]["change"].get("after"),
            }
            out.append(rc)
    return {"resource_changes": out}


def _update_cost(cfg, rc: dict, sps: dict) -> tuple[float | None, str]:
    after, _ = monthly_today(cfg, {"type": rc["type"], "change": {"after": rc["change"]["after"]}}, sps)
    before, how = monthly_today(cfg, {"type": rc["type"], "change": {"after": rc["change"]["before"]}}, sps)
    if after is None or before is None:
        return None, how
    return after - before, f"change: ${before:,.2f} -> ${after:,.2f} per month"


def check(cfg, plan: dict, growth: dict, service_per_site: dict) -> dict:
    required = cfg["ci"]["required_tags"]
    rows, missing = [], []
    for rc in plan.get("resource_changes", []):
        actions = rc["change"]["actions"]
        if actions == ["no-op"] or rc.get("mode") == "data":
            continue
        sign = -1.0 if actions == ["delete"] else (1.0 if "create" in actions or "update" in actions else 0.0)
        if actions == ["update"]:
            cost, how = _update_cost(cfg, rc, service_per_site)
            if cost == 0:
                continue
        else:
            cost, how = monthly_today(cfg, rc, service_per_site)
        after = rc["change"].get("after") or {}
        tags = _tags(after if sign >= 0 else rc["change"].get("before"))
        scaling = tags.get("cost_scaling", "fixed")
        if (
            "create" in actions
            and ("tags" in after or "tags_all" in after)
            and not rc["type"].startswith(UNTAGGABLE_PREFIXES)
        ):
            gap = [k for k in required if not tags.get(k)]
            if gap:
                missing.append({"address": rc["address"], "missing": gap})
        if sign == 0 or cost is None and how.startswith("no rate"):
            rows.append(
                {
                    "address": rc["address"],
                    "type": rc["type"],
                    "actions": actions,
                    "monthly": None,
                    "basis": how,
                    "scaling": scaling,
                }
            )
            continue
        monthly = sign * (cost or 0.0)
        key = SCALING.get(scaling)
        curve = growth["growth"][key] if key else [1.0] * len(growth["months"])
        rows.append(
            {
                "address": rc["address"],
                "type": rc["type"],
                "actions": actions,
                "monthly": round(monthly, 2),
                "basis": how,
                "scaling": scaling,
                "months": [round(monthly * g, 2) for g in curve],
            }
        )
    priced = [r for r in rows if r.get("months")]
    today = sum(r["monthly"] for r in priced)
    by_month = [round(sum(r["months"][i] for r in priced), 2) for i in range(len(growth["months"]))]
    total12 = round(sum(by_month), 2)
    limit = cfg["ci"]["max_added_12m_usd"]
    approved = os.environ.get("FLOWCOST_COST_APPROVED") == "1"
    return {
        "monthly_today": round(today, 2),
        "months": growth["months"],
        "by_month": by_month,
        "added_12m": total12,
        "flat_12m": round(today * 12, 2),
        "limit_12m": limit,
        "over_limit": total12 > limit,
        "approved": approved,
        "missing_tags": missing,
        "resources": rows,
        "growth_model": growth.get("model"),
        "history_end": growth.get("history_end"),
        "ok": not missing and (total12 <= limit or approved),
    }


def markdown(r: dict) -> str:
    lines = ["### FlowCost: cost of this change", ""]
    lines.append(
        f"**Monthly cost today: ${r['monthly_today']:,.2f}** &nbsp;·&nbsp; "
        f"**next 12 months with forecast growth: ${r['added_12m']:,.2f}** "
        f"(flat: ${r['flat_12m']:,.2f})"
    )
    lines += ["", "| Resource | Action | Monthly today | Scales with | Basis |", "|---|---|---:|---|---|"]
    for x in r["resources"]:
        m = "n/a" if x["monthly"] is None else f"${x['monthly']:,.2f}"
        lines.append(f"| `{x['address']}` | {'/'.join(x['actions'])} | {m} | {x['scaling']} | {x['basis']} |")
    lines += ["", "<details><summary>Month by month</summary>", "", "| Month | Cost |", "|---|---:|"]
    lines += [f"| {m} | ${c:,.2f} |" for m, c in zip(r["months"], r["by_month"], strict=True)]
    lines += [
        "",
        f"Growth from `reports/growth.json` ({r['growth_model']}, history to {r['history_end']}).",
        "</details>",
        "",
    ]
    if r["missing_tags"]:
        lines.append("**Missing required tags:**")
        lines += [f"- `{m['address']}`: {', '.join(m['missing'])}" for m in r["missing_tags"]]
        lines.append("")
    if r["over_limit"]:
        state = "approved with the `cost-approved` label" if r["approved"] else "add the `cost-approved` label to merge"
        lines.append(f"**Above the 12-month limit of ${r['limit_12m']:,.0f}**: {state}.")
    lines.append("")
    lines.append("Result: " + ("pass" if r["ok"] else "**fail**"))
    return "\n".join(lines) + "\n"


def run(cfg, plan_path: str, out_md: str | None = None, out_json: str | None = None, base_path: str | None = None) -> int:
    plan = json.loads(Path(plan_path).read_text())
    if base_path:
        plan = diff(json.loads(Path(base_path).read_text()), plan)
    growth = json.loads((cfg.reports / "growth.json").read_text())
    sps = json.loads((cfg.reports / "service_per_site.json").read_text())
    r = check(cfg, plan, growth, sps)
    md = markdown(r)
    if out_md:
        Path(out_md).write_text(md)
    if out_json:
        Path(out_json).write_text(json.dumps(r, indent=2))
    sys.stdout.write(md)
    return 0 if r["ok"] else 1
