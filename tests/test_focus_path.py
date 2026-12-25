"""The FOCUS 1.x path end to end: generate in FOCUS, ingest, dbt build, same billable total as CUR 2.0."""

import shutil

from flowcost import __main__ as cli
from flowcost import config, generate, ingest, warehouse


def test_focus_build_matches_cur2_total(cfg, tmp_path):
    shutil.copy(cfg.path, tmp_path / "config.toml")
    f = config.load(tmp_path / "config.toml")
    f.raw["source"] = {**f.raw["source"], "format": "focus"}
    generate.run(f)
    ingest.run(f)
    cli.dbt_build(f)
    focus = warehouse.read(f, "select sum(cost) c from gold.fct_cost_allocated")["c"][0]
    cur2 = warehouse.read(cfg, "select sum(cost) c from gold.fct_cost_allocated")["c"][0]
    assert abs(focus - cur2) < 0.01
    methods = set(warehouse.read(f, "select distinct method from gold.fct_cost_allocated")["method"])
    assert "eks_split" not in methods  # FOCUS carries no split cost allocation rows: nodes are shared by sensors
