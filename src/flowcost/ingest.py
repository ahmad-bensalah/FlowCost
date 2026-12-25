"""Bronze layer: copy the Data Export, Cost Explorer totals and business data into data/bronze/.

Two sources share one code path:
- "s3": a real CUR 2.0 / FOCUS 1.x Data Export in S3, listed and downloaded with boto3;
- "generated": the same layout on local disk (data/export/), written by generate.py.

Data Exports with "overwrite" delivery rewrite a whole billing period at each refresh, so the
unit of ingestion is the BILLING_PERIOD partition: a partition is replaced as a whole when its
files change (size or ETag), never appended to.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import re
import shutil
from pathlib import Path

import pandas as pd

PERIOD = re.compile(r"BILLING_PERIOD=(\d{4}-\d{2})/")


def _bucket(cfg) -> str:
    b = cfg["source"].get("bucket") or os.environ.get("FLOWCOST_CUR_BUCKET", "")
    if not b:
        raise SystemExit("source.kind = 's3' needs source.bucket or FLOWCOST_CUR_BUCKET")
    return b


def list_export(s3, bucket: str, prefix: str, export_name: str) -> dict[str, list[dict]]:
    """Data files of an export grouped by billing period: {'2026-05': [{'Key', 'Size', 'ETag'}, ...]}."""
    root = f"{prefix.strip('/')}/{export_name}/data/"
    out: dict[str, list[dict]] = {}
    for page in s3.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=root):
        for obj in page.get("Contents", []):
            m = PERIOD.search(obj["Key"])
            if m and obj["Key"].endswith(".parquet"):
                out.setdefault(m.group(1), []).append({"Key": obj["Key"], "Size": obj["Size"], "ETag": obj.get("ETag", "")})
    return out


def from_s3(cfg, s3=None) -> dict:
    """Download changed billing periods of the export into data/bronze/<format>/BILLING_PERIOD=*/."""
    import boto3

    src = cfg["source"]
    s3 = s3 or boto3.client("s3")
    bucket = _bucket(cfg)
    fmt = src.get("format", "cur2")
    dest = cfg.bronze / fmt
    state_file = cfg.bronze / f"_{fmt}_state.json"
    state = json.loads(state_file.read_text()) if state_file.exists() else {}
    periods = list_export(s3, bucket, src["prefix"], src["export_name"])
    changed = []
    for period, objs in sorted(periods.items()):
        sig = sorted((o["Key"], o["Size"], o["ETag"]) for o in objs)
        if state.get(period) == [list(x) for x in sig] and (dest / f"BILLING_PERIOD={period}").exists():
            continue
        part = dest / f"BILLING_PERIOD={period}"
        if part.exists():
            shutil.rmtree(part)
        part.mkdir(parents=True)
        for i, o in enumerate(objs):
            s3.download_file(bucket, o["Key"], str(part / f"part-{i:05d}.parquet"))
        state[period] = [list(x) for x in sig]
        changed.append(period)
    state_file.parent.mkdir(parents=True, exist_ok=True)
    state_file.write_text(json.dumps(state, indent=1))
    return {"source": f"s3://{bucket}/{src['prefix']}/{src['export_name']}", "periods": len(periods), "changed": changed}


def from_local(cfg) -> dict:
    """Same as from_s3, for the export on local disk (the generated dataset)."""
    src = cfg["source"]
    fmt = src.get("format", "cur2")
    root = cfg.export_root / src["prefix"] / src["export_name"] / "data"
    dest = cfg.bronze / fmt
    if dest.exists():
        shutil.rmtree(dest)
    periods = []
    for part in sorted(root.glob("BILLING_PERIOD=*")):
        out = dest / part.name
        out.mkdir(parents=True)
        for i, f in enumerate(sorted(part.glob("*.parquet"))):
            shutil.copyfile(f, out / f"part-{i:05d}.parquet")
        periods.append(part.name.split("=")[1])
    return {"source": str(root), "periods": len(periods), "changed": periods}


def cost_explorer(cfg, start: str, end: str, ce=None) -> pd.DataFrame:
    """Daily unblended cost per service from Cost Explorer (end exclusive). Used to reconcile the CUR."""
    import boto3

    ce = ce or boto3.client("ce", region_name="us-east-1")
    rows, token = [], None
    while True:
        kw = {
            "TimePeriod": {"Start": start, "End": end},
            "Granularity": "DAILY",
            "Metrics": ["UnblendedCost"],
            "GroupBy": [{"Type": "DIMENSION", "Key": "SERVICE"}],
            "Filter": {"Not": {"Dimensions": {"Key": "RECORD_TYPE", "Values": ["Tax", "Credit", "Refund"]}}},
        }
        if token:
            kw["NextPageToken"] = token
        resp = ce.get_cost_and_usage(**kw)
        for r in resp["ResultsByTime"]:
            for grp in r.get("Groups", []):
                m = grp["Metrics"]["UnblendedCost"]
                rows.append(
                    {
                        "day": r["TimePeriod"]["Start"],
                        "service": grp["Keys"][0],
                        "cost": float(m["Amount"]),
                        "unit": m["Unit"],
                    }
                )
        token = resp.get("NextPageToken")
        if not token:
            break
    df = pd.DataFrame(rows, columns=["day", "service", "cost", "unit"])
    if not df.empty:
        cfg.bronze.mkdir(parents=True, exist_ok=True)
        df.to_parquet(cfg.bronze / "ce_daily.parquet", index=False)
    return df


def cloudwatch_cpu(instance_ids: list[str], start: dt.datetime, end: dt.datetime, cw=None) -> pd.DataFrame:
    """Daily p95 CPUUtilization per EC2 instance, the input of the right-sizing and idle checks."""
    import boto3

    cw = cw or boto3.client("cloudwatch")
    rows = []
    for iid in instance_ids:
        resp = cw.get_metric_statistics(
            Namespace="AWS/EC2",
            MetricName="CPUUtilization",
            Dimensions=[{"Name": "InstanceId", "Value": iid}],
            StartTime=start,
            EndTime=end,
            Period=86400,
            ExtendedStatistics=["p95"],
        )
        for p in resp["Datapoints"]:
            rows.append({"day": p["Timestamp"].date(), "resource_id": iid, "cpu_p95": float(p["ExtendedStatistics"]["p95"])})
    return pd.DataFrame(rows, columns=["day", "resource_id", "cpu_p95"])


def business(cfg) -> list[str]:
    """Drivers, sites and CPU metrics: copied as they are; on a real account these come from the product's own stores."""
    out = cfg.bronze / "business"
    out.mkdir(parents=True, exist_ok=True)
    names = []
    for f in sorted(Path(cfg.business).glob("*.parquet")):
        shutil.copyfile(f, out / f.name)
        names.append(f.name)
    return names


def run(cfg) -> dict:
    kind = cfg["source"]["kind"]
    res = from_s3(cfg) if kind == "s3" else from_local(cfg)
    res["business"] = business(cfg)
    if cfg["source"].get("cost_explorer"):
        g = cfg["generator"]
        end = (dt.date.fromisoformat(g["end"]) + dt.timedelta(days=1)).isoformat()
        res["cost_explorer_rows"] = len(cost_explorer(cfg, g["start"], end))
    return res
