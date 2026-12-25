"""The OpenTofu inputs stay in step with config.toml."""

import re

from flowcost import config
from flowcost.config import ROOT


def test_tfvars_sites_match_config():
    text = (ROOT / "infra" / "sites.auto.tfvars").read_text()
    found = {
        m.group(1): (m.group(2), m.group(3), int(m.group(4)), m.group(5) is None)
        for m in re.finditer(
            r'"(\w+-\d+)" = \{ kind = "(\w+)", customer = "([\w-]+)", sensors = (\d+)(, lifecycle = false)? \}', text
        )
    }
    cfg = config.load()
    want = {s["id"]: (s["kind"], s["customer"], s["sensors"], s["lifecycle"]) for s in cfg.sites}
    assert found == want


def test_export_query_reads_what_dbt_uses():
    tf = (ROOT / "infra" / "modules" / "billing" / "main.tf").read_text()
    sql = (ROOT / "dbt" / "models" / "silver" / "stg_line_items.sql").read_text().split("{% else %}")[1]
    used = set(re.findall(r"\b((?:bill|line_item|pricing|product|split_line_item|resource)_[a-z_]+)\b", sql))
    used -= set(re.findall(r"\bas\s+(\w+)", sql))  # output aliases, not CUR columns
    for col in used:
        assert f'"{col}"' in tf, col
