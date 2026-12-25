from flowcost import warehouse


def test_allocation_keeps_every_dollar(cfg):
    a = warehouse.read(cfg, "select sum(cost) c from gold.fct_cost_allocated")["c"][0]
    u = warehouse.read(cfg, "select sum(cost) c from silver.stg_usage where split_parent is null")["c"][0]
    assert abs(a - u) < 0.01


def test_tax_lines_are_not_usage(cfg):
    n = warehouse.read(cfg, "select count(*) n from silver.stg_usage where line_item_type = 'Tax'")["n"][0]
    t = warehouse.read(cfg, "select count(*) n from silver.stg_line_items where line_item_type = 'Tax'")["n"][0]
    assert n == 0 and t > 0


def test_methods_and_k8s_split(cfg):
    m = warehouse.read(cfg, "select method, sum(cost) c from gold.fct_cost_allocated group by 1")
    assert set(m["method"]) == {"tag", "resource_name", "eks_split", "shared_by_sensors"}
    ns = warehouse.read(cfg, "select distinct namespace from gold.fct_k8s_namespace_daily")["namespace"]
    assert set(ns) == {"apt-01", "apt-03", "apt-05", "stn-01", "stn-02"}


def test_untagged_stream_is_allocated_by_name(cfg):
    df = warehouse.read(
        cfg,
        """select site, method from gold.fct_cost_allocated
        where resource_id like '%flowcost-apt-05-points' and day < date '2025-09-01' limit 1""",
    )
    assert df.iloc[0].tolist() == ["apt-05", "resource_name"]


def test_tag_coverage_improves_after_policy(cfg):
    cov = warehouse.read(cfg, "select month, coverage from gold.rpt_tag_coverage where tag_key = 'team' order by month")
    before = cov[cov.month.astype(str) < "2025-09-01"]["coverage"].min()
    after = cov[cov.month.astype(str) >= "2025-09-01"]["coverage"].min()
    assert after > before


def test_unit_cost(cfg):
    u = warehouse.read(cfg, "select * from gold.fct_unit_cost_monthly where days_live >= 28")
    assert (u["cost_per_1k_people"] > 0).all()
    ok = (u["cost"] * 1000 / u["people_tracked"] - u["cost_per_1k_people"]).abs().max()
    assert ok < 1e-9
