"""Generate the demo dataset: an AWS CUR 2.0 Data Export (or FOCUS 1.0) for the sites in config.toml.

Usage is a function of the business drivers (drivers.py) and is priced with the public
eu-west-3 On-Demand rates in seed/aws_prices_eu-west-3.json. The export is written in the
layout AWS Data Exports uses in S3, under data/export/:

    <prefix>/<export_name>/data/BILLING_PERIOD=YYYY-MM/<export_name>-00001.snappy.parquet

so the ingest step reads it exactly as it reads a real bucket. Business data (drivers, the
site plan, CloudWatch CPU) goes to data/business/; the injected incidents go to
data/truth/anomalies.json and are used only to score the detector.
"""

from __future__ import annotations

import calendar
import hashlib
import json
import shutil

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from . import drivers

EKS_NODE = "c6i.2xlarge"
NODE_VCPU = 8
NODE_TARGET_UTIL = 0.70
VCPU_H_PER_SENSOR = 3.6  # always-on point-cloud processing, vCPU-hours per sensor per day
VCPU_H_PER_1K_PEOPLE = 6.0  # tracking load, vCPU-hours per 1,000 people tracked
SPLIT_CPU_WEIGHT = 0.7  # share of a node's cost carried by the vCPU split rows (the rest: memory)
GB_PER_SENSOR_DAY = 0.05  # point-cloud snippets kept per sensor and day
GB_PER_1K_PEOPLE = 0.004  # trajectories per 1,000 people
LOG_GB_PER_SENSOR = 0.01
LOG_GB_PER_1M_PEOPLE = 3.0
DT_GB_FIXED = 2.0
DT_GB_PER_1K_PEOPLE = 0.05
SENSORS_PER_SHARD = 12
TAG_POLICY_DAY = "2025-09-01"  # tag policy enforced from this day; earlier gaps are fixed then

SERVICE_NAME = {
    "AmazonEC2": ("Amazon Elastic Compute Cloud", "Compute"),
    "AmazonEKS": ("Amazon Elastic Kubernetes Service", "Compute"),
    "AmazonS3": ("Amazon Simple Storage Service", "Storage"),
    "AmazonKinesis": ("Amazon Kinesis", "Analytics"),
    "AmazonCloudWatch": ("AmazonCloudWatch", "Management and Governance"),
    "AWSDataTransfer": ("AWS Data Transfer", "Networking"),
    "AmazonVPC": ("Amazon Virtual Private Cloud", "Networking"),
}
TAG_KEYS = ["site", "customer", "environment", "team"]


class Rows:
    """Collects usage rows column-wise; priced and turned into CUR 2.0 at the end."""

    COLS = [
        "day",
        "account",
        "product_code",
        "usage_type",
        "operation",
        "resource_id",
        "usage",
        "unit",
        "rate",
        "cost",
        "instance_type",
        *[f"tag_{k}" for k in TAG_KEYS],
        "tag_eks_namespace",
        "tag_eks_cluster",
        "split_parent",
        "split_usage",
        "split_ratio",
        "split_cost",
        "split_unused",
    ]

    def __init__(self):
        self.parts: list[pd.DataFrame] = []

    def add(self, **cols):
        n = max(len(v) for v in cols.values() if isinstance(v, (np.ndarray, list, pd.Series, pd.Index)))
        df = pd.DataFrame(
            {k: (v if isinstance(v, (np.ndarray, list, pd.Series, pd.Index)) else [v] * n) for k, v in cols.items()}
        )
        if "cost" not in df:
            df["cost"] = df["usage"] * df["rate"]
        self.parts.append(df)

    def frame(self) -> pd.DataFrame:
        df = pd.concat(self.parts, ignore_index=True)
        for c in self.COLS:
            if c not in df:
                df[c] = None
        return df[self.COLS]


def _lagged(cum: np.ndarray, n: int) -> np.ndarray:
    """cum shifted by n days (0 before): the amount stored n days ago."""
    return np.concatenate([np.zeros(n), cum[:-n]]) if n < len(cum) else np.zeros(len(cum))


def _gb_month(days: pd.DatetimeIndex) -> np.ndarray:
    """GB-Mo for one GB stored one day: CUR meters daily storage as a fraction of the month."""
    return 1.0 / np.array([calendar.monthrange(d.year, d.month)[1] for d in days])


def _ids(prefix: str, n: int, seed: str, width: int = 17) -> list[str]:
    return [prefix + hashlib.sha1(f"{seed}-{i}".encode()).hexdigest()[:width] for i in range(n)]


def accounts(cfg) -> dict[str, tuple[str, str]]:
    rng = np.random.default_rng(cfg["generator"]["seed"] + 1)
    names = ["management", "platform-prod", "data-prod", "staging", "dev"]
    return {n: (str(rng.integers(10**11, 10**12)), n) for n in names}


def anomalies(cfg) -> list[dict]:
    """Injected incidents inside the scanned window. The detector never reads this list."""
    end = pd.Timestamp(cfg["generator"]["end"])
    w = cfg["anomaly"]["window"]
    first = end - pd.Timedelta(days=w - 1)

    def at(frac: float) -> str:
        return (first + pd.Timedelta(days=int(w * frac))).date().isoformat()

    return [
        {
            "id": "gpu-left-running",
            "site": "apt-03",
            "start": at(0.18),
            "days": 14,
            "service": "AmazonEC2",
            "env": "dev",
            "team": "perception",
            "cause": "4 g4dn.xlarge dev instances left running after a model test",
        },
        {
            "id": "debug-logging",
            "site": "stn-02",
            "start": at(0.33),
            "days": 10,
            "service": "AmazonCloudWatch",
            "env": "prod",
            "team": "platform",
            "cause": "DEBUG log level shipped to prod: log ingestion x25",
        },
        {
            "id": "pod-retry-loop",
            "site": "apt-05",
            "start": at(0.58),
            "days": 7,
            "service": "AmazonEC2",
            "env": "prod",
            "team": "perception",
            "cause": "tracking pods in a retry loop in namespace apt-05: CPU requests x3",
        },
        {
            "id": "api-polling",
            "site": "apt-01",
            "start": at(0.83),
            "days": 5,
            "service": "AWSDataTransfer",
            "env": "prod",
            "team": "perception",
            "cause": "a client integration polling the export API: +900 GB/day out",
        },
    ]


def _window(an: dict, days: pd.DatetimeIndex) -> np.ndarray:
    s = pd.Timestamp(an["start"])
    return np.asarray((days >= s) & (days < s + pd.Timedelta(days=an["days"])))


def build(cfg) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame, list[dict]]:
    g = cfg["generator"]
    acct = accounts(cfg)
    days = pd.date_range(g["start"], g["end"], freq="D")
    drv = drivers.build(cfg, g["start"], g["end"], actual=True, sites=cfg.sites)
    drv["day"] = pd.to_datetime(drv["day"])
    sites = {s["id"]: s for s in cfg.sites}
    an = {a["id"]: a for a in anomalies(cfg)}
    rows = Rows()
    cpu = []
    gbm = _gb_month(days)
    policy = np.asarray(days >= pd.Timestamp(TAG_POLICY_DAY))
    r = cfg.rate

    # 1. Shared prod EKS cluster: nodes sized on the summed demand, split per namespace (= site).
    piv = lambda col: drv.pivot(index="day", columns="site", values=col).reindex(days).fillna(0)  # noqa: E731
    sens, ppl = piv("sensors"), piv("people_tracked")
    demand = sens * VCPU_H_PER_SENSOR + ppl / 1000 * VCPU_H_PER_1K_PEOPLE
    demand.loc[_window(an["pod-retry-loop"], days), "apt-05"] *= 3
    total = demand.sum(axis=1).to_numpy()
    n_nodes = np.ceil(total / (NODE_VCPU * 24 * NODE_TARGET_UTIL)).astype(int)
    node_ids = _ids("i-", int(n_nodes.max()), "eks-node")
    node_rate = r("AmazonEC2", f"EUW3-BoxUsage:{EKS_NODE}")
    cluster = "prod-euw3"
    pa_id = acct["platform-prod"][0]
    ns = list(demand.columns)
    for t, day in enumerate(days):
        k = n_nodes[t]
        ids = node_ids[:k]
        util = total[t] / (k * NODE_VCPU * 24)
        rows.add(
            day=day,
            account="platform-prod",
            product_code="AmazonEC2",
            usage_type=f"EUW3-BoxUsage:{EKS_NODE}",
            operation="RunInstances",
            resource_id=ids,
            usage=np.full(k, 24.0),
            unit="Hrs",
            rate=node_rate,
            instance_type=EKS_NODE,
            tag_environment="prod",
            tag_team="platform",
            tag_eks_cluster=cluster,
        )
        share = demand.iloc[t].to_numpy() / total[t]
        live = share > 0
        sh = share[live]
        names = np.array(ns)[live]
        node_cost = 24 * node_rate
        for kind, weight, per_node in (("vCPU", SPLIT_CPU_WEIGHT, NODE_VCPU * 24), ("GB", 1 - SPLIT_CPU_WEIGHT, 16 * 24)):
            parent = np.repeat(ids, len(sh))
            s = np.tile(sh, k)
            nm = np.tile(names, k)
            rows.add(
                day=day,
                account="platform-prod",
                product_code="AmazonEC2",
                usage_type=f"EUW3-EKS-EC2-{kind}-Hours",
                operation="EKSPod-EC2",
                resource_id=[f"arn:aws:eks:eu-west-3:{pa_id}:pod/{cluster}/{x}" for x in nm],
                usage=per_node * s * util,
                unit="Hrs",
                rate=0.0,
                cost=np.zeros(len(s)),
                tag_environment="prod",
                tag_team="perception",
                tag_eks_namespace=nm,
                tag_eks_cluster=cluster,
                split_parent=parent,
                split_usage=per_node * s * util,
                split_ratio=s * util,
                split_cost=node_cost * weight * s * util,
                split_unused=node_cost * weight * s * (1 - util),
            )
        cpu.append(
            pd.DataFrame(
                {
                    "day": day,
                    "resource_id": ids,
                    "role": "eks-node",
                    "cpu_p95": np.clip(100 * util + 12 + np.random.default_rng(t).normal(0, 3, k), 0, 100),
                }
            )
        )

    rows.add(
        day=days,
        account="platform-prod",
        product_code="AmazonEKS",
        usage_type="EUW3-AmazonEKS-Hours:perCluster",
        operation="CreateOperation",
        resource_id=f"arn:aws:eks:eu-west-3:{pa_id}:cluster/{cluster}",
        usage=np.full(len(days), 24.0),
        unit="Hours",
        rate=r("AmazonEKS", "EUW3-AmazonEKS-Hours:perCluster"),
        tag_environment="prod",
        tag_team="platform",
    )

    # 2. Per-site resources.
    for sid, site in sites.items():
        d = drv[drv.site == sid].set_index("day").reindex(days).fillna(0)
        live = (d["sensors"] > 0).to_numpy()
        if not live.any():
            continue
        dd = days[live]
        sensors = d["sensors"].to_numpy()[live]
        people = d["people_tracked"].to_numpy()[live]
        tags = {"tag_site": sid, "tag_customer": site["customer"], "tag_environment": "prod"}

        # S3: trajectories + point-cloud snippets, aged into IA / Glacier IR when the bucket has a lifecycle rule.
        new_gb = sensors * GB_PER_SENSOR_DAY + people / 1000 * GB_PER_1K_PEOPLE
        cum = np.cumsum(new_gb)
        ia, gir = cfg["savings"]["ia_after_days"], cfg["savings"]["gir_after_days"]
        if site["lifecycle"]:
            std, sia, glc = cum - _lagged(cum, ia), _lagged(cum, ia) - _lagged(cum, gir), _lagged(cum, gir)
        else:
            std, sia, glc = cum, np.zeros_like(cum), np.zeros_like(cum)
        bucket = f"flowcost-{sid}-tracks"
        s3tags = dict(tags, tag_team="data")
        team_gap = sid in ("apt-03", "stn-03")
        s3team = np.where(team_gap & ~policy[live], None, "data")
        gm = gbm[live]
        for ut, gb in (
            ("EUW3-TimedStorage-ByteHrs", std),
            ("EUW3-TimedStorage-SIA-ByteHrs", sia),
            ("EUW3-TimedStorage-GIR-ByteHrs", glc),
        ):
            m = gb > 0
            if m.any():
                rows.add(
                    day=dd[m],
                    account="data-prod",
                    product_code="AmazonS3",
                    usage_type=ut,
                    operation="StandardStorage",
                    resource_id=bucket,
                    usage=gb[m] * gm[m],
                    unit="GB-Mo",
                    rate=r("AmazonS3", ut),
                    **{**s3tags, "tag_team": s3team[m]},
                )
        rows.add(
            day=dd,
            account="data-prod",
            product_code="AmazonS3",
            usage_type="EUW3-Requests-Tier1",
            operation="PutObject",
            resource_id=bucket,
            usage=people / 1000 * 20 + sensors * 50,
            unit="Requests",
            rate=r("AmazonS3", "EUW3-Requests-Tier1"),
            **{**s3tags, "tag_team": s3team},
        )

        # Kinesis Data Streams: one shard per 12 sensors; apt-05's stream was created untagged.
        stream = f"arn:aws:kinesis:eu-west-3:{pa_id}:stream/flowcost-{sid}-points"
        ktags = dict(tags, tag_team="perception")
        if sid == "apt-05":
            ktags = {k: np.where(policy[live], v, None) for k, v in ktags.items()}
        shards = np.ceil(sensors / SENSORS_PER_SHARD)
        rows.add(
            day=dd,
            account="platform-prod",
            product_code="AmazonKinesis",
            usage_type="EUW3-Storage-ShardHour",
            operation="shardHourStorage",
            resource_id=stream,
            usage=shards * 24,
            unit="ShardHour",
            rate=r("AmazonKinesis", "EUW3-Storage-ShardHour"),
            **ktags,
        )
        rows.add(
            day=dd,
            account="platform-prod",
            product_code="AmazonKinesis",
            usage_type="EUW3-PutRequestPayloadUnits",
            operation="PutRecords",
            resource_id=stream,
            usage=sensors * 172800.0,
            unit="PutRequest",
            rate=r("AmazonKinesis", "EUW3-PutRequestPayloadUnits"),
            **ktags,
        )

        # CloudWatch Logs ingestion and storage (30-day retention).
        logs = sensors * LOG_GB_PER_SENSOR + people / 1e6 * LOG_GB_PER_1M_PEOPLE
        if sid == an["debug-logging"]["site"]:
            logs = np.where(_window(an["debug-logging"], dd), logs * 25, logs)
        group = f"arn:aws:logs:eu-west-3:{pa_id}:log-group:/flowcost/{sid}/tracking"
        ltags = dict(tags, tag_team="platform")
        rows.add(
            day=dd,
            account="platform-prod",
            product_code="AmazonCloudWatch",
            usage_type="EUW3-DataProcessing-Bytes",
            operation="PutLogEvents",
            resource_id=group,
            usage=logs,
            unit="GB",
            rate=r("AmazonCloudWatch", "EUW3-DataProcessing-Bytes"),
            **ltags,
        )
        stored = pd.Series(logs * 0.15).rolling(30, min_periods=1).sum().to_numpy()
        rows.add(
            day=dd,
            account="platform-prod",
            product_code="AmazonCloudWatch",
            usage_type="EUW3-TimedStorage-ByteHrs",
            operation="HourlyStorageMetering",
            resource_id=group,
            usage=stored * gm,
            unit="GB-Mo",
            rate=r("AmazonCloudWatch", "EUW3-TimedStorage-ByteHrs"),
            **ltags,
        )

        # Data transfer out through the site's load balancer, and its two public IPv4 addresses.
        alb = f"arn:aws:elasticloadbalancing:eu-west-3:{pa_id}:loadbalancer/app/flowcost-{sid}/{_ids('', 1, sid, 16)[0]}"
        gb_out = DT_GB_FIXED + people / 1000 * DT_GB_PER_1K_PEOPLE
        if sid == an["api-polling"]["site"]:
            gb_out = np.where(_window(an["api-polling"], dd), gb_out + 900, gb_out)
        atags = dict(tags, tag_team="perception")
        rows.add(
            day=dd,
            account="platform-prod",
            product_code="AWSDataTransfer",
            usage_type="EUW3-DataTransfer-Out-Bytes",
            operation="LoadBalancing-PublicIP-Out",
            resource_id=alb,
            usage=gb_out,
            unit="GB",
            rate=r("AWSDataTransfer", "EUW3-DataTransfer-Out-Bytes"),
            **atags,
        )
        rows.add(
            day=dd,
            account="platform-prod",
            product_code="AmazonVPC",
            usage_type="EUW3-PublicIPv4:InUseAddress",
            operation="AssociateAddressVPC",
            resource_id=alb,
            usage=np.full(len(dd), 48.0),
            unit="Hrs",
            rate=r("AmazonVPC", "EUW3-PublicIPv4:InUseAddress"),
            **dict(tags, tag_team="platform"),
        )

    # 3. Shared non-prod fleets and leftovers: allocated to sites by sensor share downstream.
    rng = np.random.default_rng(g["seed"] + 2)
    fleet = []
    for team in ("perception", "data", "platform"):
        for i in range(2):
            fleet.append(("staging", team, "m6i.xlarge", float(rng.uniform(22, 45)) if i == 0 else 14.0))
        for i in range(3):
            fleet.append(("dev", team, "t3.large", 1.5 if i == 2 else float(rng.uniform(18, 40))))
    fleet.append(("dev", "data", "m6i.2xlarge", 9.0))
    ids = _ids("i-", len(fleet), "nonprod")
    for rid, (env, team, itype, p95) in zip(ids, fleet, strict=True):
        team_tag = None if (env == "dev" and team == "data" and itype == "t3.large") else team
        rows.add(
            day=days,
            account=env,
            product_code="AmazonEC2",
            usage_type=f"EUW3-BoxUsage:{itype}",
            operation="RunInstances",
            resource_id=rid,
            usage=np.full(len(days), 24.0),
            unit="Hrs",
            rate=r("AmazonEC2", f"EUW3-BoxUsage:{itype}"),
            instance_type=itype,
            tag_environment=env,
            tag_team=team_tag,
        )
        cpu.append(
            pd.DataFrame(
                {
                    "day": days,
                    "resource_id": rid,
                    "role": f"{env}-{team}",
                    "cpu_p95": np.clip(p95 + rng.normal(0, 1.0 if p95 < 5 else 4, len(days)), 0.2, 100),
                }
            )
        )
    rows.add(
        day=days,
        account="staging",
        product_code="AmazonEKS",
        usage_type="EUW3-AmazonEKS-Hours:perCluster",
        operation="CreateOperation",
        resource_id=f"arn:aws:eks:eu-west-3:{acct['staging'][0]}:cluster/staging-euw3",
        usage=np.full(len(days), 24.0),
        unit="Hours",
        rate=r("AmazonEKS", "EUW3-AmazonEKS-Hours:perCluster"),
        tag_environment="staging",
        tag_team="platform",
    )
    for rid in _ids("eipalloc-", 3, "idle-ip"):
        rows.add(
            day=days,
            account="platform-prod",
            product_code="AmazonVPC",
            usage_type="EUW3-PublicIPv4:IdleAddress",
            operation="AllocateAddressVPC",
            resource_id=rid,
            usage=np.full(len(days), 24.0),
            unit="Hrs",
            rate=r("AmazonVPC", "EUW3-PublicIPv4:IdleAddress"),
        )

    # 4. Incident: GPU dev instances, tagged to the site whose data they were tested on.
    a = an["gpu-left-running"]
    gd = days[_window(a, days)]
    for rid in _ids("i-", 4, "gpu-test"):
        rows.add(
            day=gd,
            account="dev",
            product_code="AmazonEC2",
            usage_type="EUW3-BoxUsage:g4dn.xlarge",
            operation="RunInstances",
            resource_id=rid,
            usage=np.full(len(gd), 24.0),
            unit="Hrs",
            rate=r("AmazonEC2", "EUW3-BoxUsage:g4dn.xlarge"),
            instance_type="g4dn.xlarge",
            tag_site=a["site"],
            tag_customer=sites[a["site"]]["customer"],
            tag_environment="dev",
            tag_team="perception",
        )
        cpu.append(pd.DataFrame({"day": gd, "resource_id": rid, "role": "dev-perception", "cpu_p95": 0.6}))

    usage = rows.frame()
    usage["day"] = pd.to_datetime(usage["day"])
    truth = _score_injected(cfg, usage, drv, list(an.values()))
    return usage, drv, pd.concat(cpu, ignore_index=True), truth


def _score_injected(cfg, usage: pd.DataFrame, drv: pd.DataFrame, ans: list[dict]) -> list[dict]:
    """Extra cost each incident added, measured on the generated rows (for the README, from a file)."""
    out = []
    node_rate = cfg.rate("AmazonEC2", f"EUW3-BoxUsage:{EKS_NODE}")
    for a in ans:
        s, e = pd.Timestamp(a["start"]), pd.Timestamp(a["start"]) + pd.Timedelta(days=a["days"])
        win = usage[(usage.day >= s) & (usage.day < e)]
        if a["id"] == "gpu-left-running":
            extra = win[win.instance_type == "g4dn.xlarge"]["cost"].sum()
        elif a["id"] == "debug-logging":
            m = (win.tag_site == a["site"]) & (win.usage_type == "EUW3-DataProcessing-Bytes")
            extra = win[m]["cost"].sum() * 24 / 25
        elif a["id"] == "pod-retry-loop":
            m = (win.tag_eks_namespace == a["site"]) & win.split_cost.notna()
            alloc = (win[m]["split_cost"] + win[m]["split_unused"]).sum()
            extra = alloc * 2 / 3  # x3 demand: two thirds of the namespace's allocation is extra
        else:
            extra = a["days"] * 900 * cfg.rate("AWSDataTransfer", "EUW3-DataTransfer-Out-Bytes")
        out.append({**a, "injected_usd": round(float(extra), 2)})
    del node_rate
    return out


# ---------------------------------------------------------------- CUR 2.0 and FOCUS writers


def _tag_map(df: pd.DataFrame) -> pa.MapArray:
    keys, vals, offsets = [], [], [0]
    cols = [(f"user_{k}", df[f"tag_{k}"].to_numpy()) for k in TAG_KEYS]
    cols += [
        ("aws_eks_namespace", df["tag_eks_namespace"].to_numpy()),
        ("aws_eks_cluster_name", df["tag_eks_cluster"].to_numpy()),
    ]
    for i in range(len(df)):
        for k, arr in cols:
            v = arr[i]
            if v is not None and v == v:
                keys.append(k)
                vals.append(str(v))
        offsets.append(len(keys))
    return pa.MapArray.from_arrays(pa.array(offsets, pa.int32()), pa.array(keys, pa.string()), pa.array(vals, pa.string()))


def to_cur2(cfg, usage: pd.DataFrame) -> pa.Table:
    acct = accounts(cfg)
    df = usage.copy()
    start = df["day"].dt.tz_localize("UTC")
    end = start + pd.Timedelta(days=1)
    period = df["day"].dt.to_period("M")
    bstart = period.dt.start_time.dt.tz_localize("UTC")
    bend = (period + 1).dt.start_time.dt.tz_localize("UTC")
    payer = acct["management"]
    ids = df["account"].map(lambda a: acct[a][0])
    split = df["split_parent"].notna()
    iso = lambda s: s.dt.strftime("%Y-%m-%dT%H:%M:%SZ")  # noqa: E731
    lid = pd.util.hash_pandas_object(df[["day", "resource_id", "usage_type", "split_parent"]].astype(str), index=True)
    cols = {
        "bill_bill_type": "Anniversary",
        "bill_billing_entity": "AWS",
        "bill_billing_period_end_date": bend,
        "bill_billing_period_start_date": bstart,
        "bill_invoice_id": "",
        "bill_invoicing_entity": "Amazon Web Services EMEA SARL",
        "bill_payer_account_id": payer[0],
        "bill_payer_account_name": payer[1],
        "identity_line_item_id": lid.map(lambda h: hashlib.sha1(str(h).encode()).hexdigest()),
        "identity_time_interval": iso(start) + "/" + iso(end),
        "line_item_availability_zone": np.where(df["product_code"] == "AmazonEC2", "eu-west-3a", ""),
        "line_item_currency_code": "USD",
        "line_item_line_item_description": np.where(
            split, "EKS split cost allocation", "$" + df["rate"].map(lambda x: f"{x:.10g}") + " per " + df["unit"]
        ),
        "line_item_line_item_type": "Usage",
        "line_item_operation": df["operation"],
        "line_item_product_code": df["product_code"],
        "line_item_resource_id": df["resource_id"],
        "line_item_unblended_cost": df["cost"].astype(float),
        "line_item_unblended_rate": df["rate"].map(lambda x: f"{x:.10g}"),
        "line_item_blended_cost": df["cost"].astype(float),
        "line_item_usage_account_id": ids,
        "line_item_usage_account_name": df["account"],
        "line_item_usage_amount": df["usage"].astype(float),
        "line_item_usage_end_date": end,
        "line_item_usage_start_date": start,
        "line_item_usage_type": df["usage_type"],
        "pricing_public_on_demand_cost": df["cost"].astype(float),
        "pricing_public_on_demand_rate": df["rate"].map(lambda x: f"{x:.10g}"),
        "pricing_term": "OnDemand",
        "pricing_unit": df["unit"],
        "product_instance_type": df["instance_type"].fillna(""),
        "product_region_code": "eu-west-3",
        "product_servicecode": df["product_code"],
        "savings_plan_savings_plan_a_r_n": "",
        "savings_plan_savings_plan_effective_cost": 0.0,
        "split_line_item_parent_resource_id": df["split_parent"],
        "split_line_item_split_usage": df["split_usage"].astype(float),
        "split_line_item_split_usage_ratio": df["split_ratio"].astype(float),
        "split_line_item_split_cost": df["split_cost"].astype(float),
        "split_line_item_unused_cost": df["split_unused"].astype(float),
        "split_line_item_public_on_demand_split_cost": df["split_cost"].astype(float),
        "split_line_item_public_on_demand_unused_cost": df["split_unused"].astype(float),
    }
    n = len(df)
    arrays = {k: (pa.array(v) if not isinstance(v, str | float) else pa.array([v] * n)) for k, v in cols.items()}
    arrays["resource_tags"] = _tag_map(df)
    pkeys = ["product_name", "servicecode", "region"]
    names = df["product_code"].map(lambda c: SERVICE_NAME[c][0])
    pk, pv, off = [], [], [0]
    for nm, sc in zip(names, df["product_code"], strict=True):
        pk += pkeys
        pv += [nm, sc, "eu-west-3"]
        off.append(len(pk))
    arrays["product"] = pa.MapArray.from_arrays(pa.array(off, pa.int32()), pa.array(pk), pa.array(pv))
    return pa.table(dict(sorted(arrays.items())))


def tax_rows(cfg, cur: pa.Table) -> pa.Table:
    """One VAT line per account and billing period (filtered out of the forecasts in silver)."""
    df = cur.select(
        [
            "bill_billing_period_start_date",
            "bill_billing_period_end_date",
            "line_item_usage_account_id",
            "line_item_usage_account_name",
            "line_item_unblended_cost",
        ]
    ).to_pandas()
    m = df.groupby(
        [
            "bill_billing_period_start_date",
            "bill_billing_period_end_date",
            "line_item_usage_account_id",
            "line_item_usage_account_name",
        ],
        as_index=False,
    )["line_item_unblended_cost"].sum()
    out = {name: [None] * len(m) for name in cur.schema.names}
    out.update(
        {
            "bill_billing_period_start_date": m.iloc[:, 0],
            "bill_billing_period_end_date": m.iloc[:, 1],
            "line_item_usage_start_date": m.iloc[:, 0],
            "line_item_usage_end_date": m.iloc[:, 1],
            "line_item_usage_account_id": m.iloc[:, 2],
            "line_item_usage_account_name": m.iloc[:, 3],
            "line_item_unblended_cost": m.iloc[:, 4] * 0.20,
            "line_item_blended_cost": m.iloc[:, 4] * 0.20,
            "line_item_line_item_type": "Tax",
            "line_item_product_code": "AWS",
            "line_item_currency_code": "USD",
            "line_item_line_item_description": "VAT",
            "line_item_usage_amount": 0.0,
            "bill_payer_account_id": accounts(cfg)["management"][0],
            "bill_bill_type": "Anniversary",
            "identity_line_item_id": [hashlib.sha1(f"tax-{i}-{x}".encode()).hexdigest() for i, x in enumerate(m.iloc[:, 0])],
        }
    )
    cols = {}
    for f in cur.schema:
        v = out[f.name]
        if isinstance(v, str | float):
            v = [v] * len(m)
        cols[f.name] = pa.array(list(v) if not isinstance(v, list) else v, type=f.type)
    return pa.table(cols, schema=cur.schema)


def to_focus(cur: pa.Table) -> pa.Table:
    """FOCUS 1.0 columns (AWS Data Exports FOCUS table) from CUR 2.0 rows."""
    df = cur.to_pandas()
    keep = df["split_line_item_parent_resource_id"].isna()
    df = df[keep]
    tags = [dict(t) if t is not None else {} for t in df["resource_tags"]]
    svc = df["line_item_product_code"].map(lambda c: SERVICE_NAME.get(c, (c, "Other")))
    t = {
        "BilledCost": df["line_item_unblended_cost"],
        "EffectiveCost": df["line_item_unblended_cost"],
        "ListCost": df["pricing_public_on_demand_cost"].fillna(0.0),
        "ContractedCost": df["line_item_unblended_cost"],
        "BillingCurrency": "USD",
        "BillingAccountId": df["bill_payer_account_id"],
        "BillingPeriodStart": df["bill_billing_period_start_date"],
        "BillingPeriodEnd": df["bill_billing_period_end_date"],
        "ChargeCategory": df["line_item_line_item_type"].map(lambda x: "Tax" if x == "Tax" else "Usage"),
        "ChargePeriodStart": df["line_item_usage_start_date"],
        "ChargePeriodEnd": df["line_item_usage_end_date"],
        "ConsumedQuantity": df["line_item_usage_amount"],
        "PricingUnit": df["pricing_unit"],
        "ProviderName": "AWS",
        "RegionId": df["product_region_code"],
        "ResourceId": df["line_item_resource_id"],
        "ServiceName": svc.map(lambda x: x[0]),
        "ServiceCategory": svc.map(lambda x: x[1]),
        "SubAccountId": df["line_item_usage_account_id"],
        "SubAccountName": df["line_item_usage_account_name"],
        "x_Operation": df["line_item_operation"],
        "x_UsageType": df["line_item_usage_type"],
    }
    n = len(df)
    arrays = {k: (pa.array(v, from_pandas=True) if hasattr(v, "to_numpy") else pa.array([v] * n)) for k, v in t.items()}
    k, v, off = [], [], [0]
    for d in tags:
        for kk, vv in d.items():
            k.append(kk.replace("user_", "user:", 1) if kk.startswith("user_") else kk)
            v.append(vv)
        off.append(len(k))
    arrays["Tags"] = pa.MapArray.from_arrays(pa.array(off, pa.int32()), pa.array(k, pa.string()), pa.array(v, pa.string()))
    return pa.table(arrays)


def write_export(cfg, table: pa.Table, root=None) -> list[str]:
    """Write one parquet file per billing period in the Data Exports S3 layout."""
    src = cfg["source"]
    base = (root or cfg.export_root) / src["prefix"] / src["export_name"] / "data"
    if base.exists():
        shutil.rmtree(base)
    period_col = (
        "bill_billing_period_start_date" if "bill_billing_period_start_date" in table.schema.names else "BillingPeriodStart"
    )
    periods = pd.Series(table.column(period_col).to_pandas()).dt.strftime("%Y-%m")
    written = []
    for p in sorted(periods.unique()):
        idx = np.flatnonzero(periods.to_numpy() == p)
        part = base / f"BILLING_PERIOD={p}"
        part.mkdir(parents=True, exist_ok=True)
        f = part / f"{src['export_name']}-00001.snappy.parquet"
        pq.write_table(table.take(pa.array(idx)), f, compression="snappy")
        written.append(str(f))
    return written


def run(cfg) -> dict:
    usage, drv, cpu, truth = build(cfg)
    cur = to_cur2(cfg, usage)
    cur = pa.concat_tables([cur, tax_rows(cfg, cur)])
    table = to_focus(cur) if cfg["source"].get("format", "cur2") == "focus" else cur
    files = write_export(cfg, table)
    cfg.business.mkdir(parents=True, exist_ok=True)
    out = drv.copy()
    out["day"] = out["day"].dt.date
    out.to_parquet(cfg.business / "drivers.parquet", index=False)
    cpu["day"] = pd.to_datetime(cpu["day"]).dt.date
    cpu.to_parquet(cfg.business / "cloudwatch_cpu.parquet", index=False)
    _write_sites(cfg)
    (cfg.data / "truth").mkdir(parents=True, exist_ok=True)
    (cfg.data / "truth" / "anomalies.json").write_text(json.dumps(truth, indent=2))
    return {"rows": table.num_rows, "files": len(files), "cost_usd": round(float(usage["cost"].sum()), 2)}


def _write_sites(cfg) -> None:
    rows = []
    for s in drivers.all_sites(cfg):
        rows.append(
            {
                "site": s["id"],
                "kind": s["kind"],
                "customer": s["customer"],
                "sensors": s["sensors"],
                "yearly_people": s["yearly_people"],
                "go_live": s["go_live"],
                "lifecycle": bool(s.get("lifecycle", True)),
                "planned": s["id"] not in {x["id"] for x in cfg.sites},
            }
        )
    pd.DataFrame(rows).to_parquet(cfg.business / "sites.parquet", index=False)
    exp = [
        {"site": p["site"], "sensors_added": p["sensors_added"], "go_live": p["go_live"]}
        for p in cfg.plan
        if "sensors_added" in p
    ]
    pd.DataFrame(exp, columns=["site", "sensors_added", "go_live"]).to_parquet(
        cfg.business / "expansions.parquet", index=False
    )
