"""The real-account path, against moto: S3 Data Export, Cost Explorer, CloudWatch."""

import datetime as dt
import shutil

import boto3
import pytest
import requests
from moto import mock_aws

from flowcost import config, ingest


@pytest.fixture
def s3cfg(cfg, tmp_path):
    shutil.copy(cfg.path, tmp_path / "config.toml")
    c = config.load(tmp_path / "config.toml")
    c.raw["source"] = {**c.raw["source"], "kind": "s3", "bucket": "billing-exports"}
    return c


def _upload(s3, cfg, src_cfg, periods=None):
    s = src_cfg["source"]
    root = src_cfg.export_root / s["prefix"] / s["export_name"] / "data"
    for f in sorted(root.glob("BILLING_PERIOD=*/*.parquet")):
        period = f.parent.name
        if periods and period.split("=")[1] not in periods:
            continue
        s3.upload_file(str(f), "billing-exports", f"{s['prefix']}/{s['export_name']}/data/{period}/{f.name}")


@mock_aws
def test_s3_export_is_ingested_by_billing_period(cfg, s3cfg):
    s3 = boto3.client("s3", region_name="eu-west-3")
    s3.create_bucket(Bucket="billing-exports", CreateBucketConfiguration={"LocationConstraint": "eu-west-3"})
    _upload(s3, s3cfg, cfg)
    first = ingest.from_s3(s3cfg, s3)
    assert first["periods"] == 10 and len(first["changed"]) == 10
    assert len(list((s3cfg.bronze / "cur2").glob("BILLING_PERIOD=*/*.parquet"))) == 10
    again = ingest.from_s3(s3cfg, s3)
    assert again["changed"] == []  # unchanged partitions are not downloaded twice
    # Data Exports rewrite the open month: a new file appears in its partition.
    s3.put_object(
        Bucket="billing-exports",
        Key="cur/flowcost-cur2/data/BILLING_PERIOD=2025-10/flowcost-cur2-00002.snappy.parquet",
        Body=b"PAR1",
    )
    third = ingest.from_s3(s3cfg, s3)
    assert third["changed"] == ["2025-10"]


@mock_aws
def test_missing_bucket_setting_stops(cfg, s3cfg, monkeypatch):
    s3cfg.raw["source"]["bucket"] = ""
    monkeypatch.delenv("FLOWCOST_CUR_BUCKET", raising=False)
    with pytest.raises(SystemExit):
        ingest.from_s3(s3cfg, boto3.client("s3", region_name="eu-west-3"))


@mock_aws
def test_cost_explorer_daily_by_service(s3cfg):
    results = {
        "results": [
            {
                "ResultsByTime": [
                    {
                        "TimePeriod": {"Start": "2025-10-01", "End": "2025-10-02"},
                        "Estimated": False,
                        "Total": {},
                        "Groups": [
                            {
                                "Keys": ["Amazon Elastic Compute Cloud - Compute"],
                                "Metrics": {"UnblendedCost": {"Amount": "812.5", "Unit": "USD"}},
                            },
                            {
                                "Keys": ["Amazon Simple Storage Service"],
                                "Metrics": {"UnblendedCost": {"Amount": "20.25", "Unit": "USD"}},
                            },
                        ],
                    },
                ],
            }
        ],
    }
    requests.post("http://motoapi.amazonaws.com/moto-api/static/ce/cost-and-usage-results", json=results, timeout=10)
    df = ingest.cost_explorer(s3cfg, "2025-10-01", "2025-10-02", boto3.client("ce", region_name="us-east-1"))
    assert df["cost"].sum() == pytest.approx(832.75)
    assert (s3cfg.bronze / "ce_daily.parquet").exists()


def test_cloudwatch_cpu_p95():
    """moto has no percentile statistics, so the p95 call is checked against a botocore Stubber."""
    from botocore.stub import ANY, Stubber

    cw = boto3.client("cloudwatch", region_name="eu-west-3", aws_access_key_id="x", aws_secret_access_key="x")
    t = dt.datetime(2025, 10, 1, tzinfo=dt.UTC)
    with Stubber(cw) as stub:
        stub.add_response(
            "get_metric_statistics",
            {"Label": "CPUUtilization", "Datapoints": [{"Timestamp": t, "ExtendedStatistics": {"p95": 4.2}}]},
            {
                "Namespace": "AWS/EC2",
                "MetricName": "CPUUtilization",
                "Dimensions": [{"Name": "InstanceId", "Value": "i-0abc"}],
                "StartTime": ANY,
                "EndTime": ANY,
                "Period": 86400,
                "ExtendedStatistics": ["p95"],
            },
        )
        df = ingest.cloudwatch_cpu(["i-0abc"], t, t + dt.timedelta(days=1), cw)
    assert df.to_dict(orient="records") == [{"day": t.date(), "resource_id": "i-0abc", "cpu_p95": 4.2}]
