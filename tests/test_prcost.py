import json

import pytest

from flowcost import config, prcost

GROWTH = {
    "model": "linear_drivers",
    "history_end": "2026-06-30",
    "months": [f"m{i}" for i in range(1, 13)],
    "growth": {"sites": [1.0] * 6 + [1.5] * 6, "sensors": [1.1] * 12, "people": [1.0] * 12, "cost": [1.0] * 12},
}
SPS = {"AmazonS3": {"median_monthly_per_site": 30.0, "site_months": 9}}
TAGS = {"site": "apt-09", "customer": "cust-z", "environment": "prod", "team": "data"}


def rc(address, type_, after, actions=("create",)):
    return {
        "address": address,
        "type": type_,
        "mode": "managed",
        "change": {"actions": list(actions), "before": None, "after": after},
    }


def test_instance_priced_and_scaled_per_site():
    cfg = config.load()
    plan = {
        "resource_changes": [
            rc(
                "aws_instance.a",
                "aws_instance",
                {"instance_type": "m6i.large", "tags_all": {**TAGS, "cost_scaling": "per_site"}},
            )
        ]
    }
    r = prcost.check(cfg, plan, GROWTH, SPS)
    month = cfg.rate("AmazonEC2", "EUW3-BoxUsage:m6i.large") * 730
    assert r["monthly_today"] == pytest.approx(month, abs=0.01)
    assert r["added_12m"] == pytest.approx(month * (6 + 9), abs=0.1)
    assert r["ok"]


def test_missing_tags_fail():
    cfg = config.load()
    plan = {"resource_changes": [rc("aws_s3_bucket.b", "aws_s3_bucket", {"bucket": "x", "tags_all": {"site": "apt-09"}})]}
    r = prcost.check(cfg, plan, GROWTH, SPS)
    assert not r["ok"] and r["missing_tags"][0]["missing"] == ["customer", "environment", "team"]
    assert r["monthly_today"] == 30.0  # usage-based: median per site from the warehouse


def test_limit_and_label(monkeypatch):
    cfg = config.load()
    plan = {
        "resource_changes": [
            rc(
                "aws_eks_node_group.n",
                "aws_eks_node_group",
                {
                    "instance_types": ["c6i.2xlarge"],
                    "scaling_config": [{"desired_size": 20}],
                    "tags_all": {**TAGS, "cost_scaling": "per_sensor"},
                },
            )
        ]
    }
    r = prcost.check(cfg, plan, GROWTH, SPS)
    assert r["over_limit"] and not r["ok"]
    monkeypatch.setenv("FLOWCOST_COST_APPROVED", "1")
    assert prcost.check(cfg, plan, GROWTH, SPS)["ok"]


def test_diff_of_two_offline_plans():
    base = {
        "resource_changes": [
            rc(
                "aws_eks_node_group.n",
                "aws_eks_node_group",
                {"instance_types": ["c6i.2xlarge"], "scaling_config": [{"desired_size": 10}], "tags_all": TAGS},
            ),
            rc("aws_eip.old", "aws_eip", {"tags_all": TAGS}),
        ]
    }
    head = {
        "resource_changes": [
            rc(
                "aws_eks_node_group.n",
                "aws_eks_node_group",
                {"instance_types": ["c6i.2xlarge"], "scaling_config": [{"desired_size": 12}], "tags_all": TAGS},
            )
        ]
    }
    d = prcost.diff(base, head)
    acts = {x["address"]: x["change"]["actions"] for x in d["resource_changes"]}
    assert acts == {"aws_eip.old": ["delete"], "aws_eks_node_group.n": ["update"]}
    cfg = config.load()
    r = prcost.check(cfg, d, GROWTH, SPS)
    node = cfg.rate("AmazonEC2", "EUW3-BoxUsage:c6i.2xlarge") * 730
    ip = cfg.rate("AmazonVPC", "EUW3-PublicIPv4:InUseAddress") * 730
    assert r["monthly_today"] == pytest.approx(2 * node - ip, abs=0.01)


def test_markdown_is_a_table():
    cfg = config.load()
    plan = {"resource_changes": [rc("aws_eip.a", "aws_eip", {"tags_all": TAGS})]}
    md = prcost.markdown(prcost.check(cfg, plan, GROWTH, SPS))
    assert "| `aws_eip.a` | create |" in md and json.dumps(GROWTH["months"])
