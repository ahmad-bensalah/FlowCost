import duckdb
import pyarrow.parquet as pq

CUR2_REQUIRED = {
    "bill_billing_period_start_date",
    "line_item_usage_start_date",
    "line_item_usage_account_id",
    "line_item_line_item_type",
    "line_item_product_code",
    "line_item_usage_type",
    "line_item_operation",
    "line_item_resource_id",
    "line_item_usage_amount",
    "line_item_unblended_cost",
    "pricing_public_on_demand_cost",
    "resource_tags",
    "product",
    "split_line_item_parent_resource_id",
    "split_line_item_split_cost",
    "split_line_item_unused_cost",
}


def _files(cfg):
    s = cfg["source"]
    return sorted((cfg.export_root / s["prefix"] / s["export_name"] / "data").glob("BILLING_PERIOD=*/*.parquet"))


def test_export_layout_and_cur2_columns(cfg):
    files = _files(cfg)
    assert len(files) == 10  # one file per billing period, Jan..Oct
    schema = pq.read_schema(files[0])
    assert set(schema.names) >= CUR2_REQUIRED
    import pyarrow as pa

    t = schema.field("resource_tags").type
    assert pa.types.is_map(t) and t.key_type == pa.string() and t.item_type == pa.string()


def test_tags_use_cur2_user_prefix(cfg):
    con = duckdb.connect()
    rows = con.execute(f"""
        select distinct unnest(map_keys(resource_tags)) k
        from read_parquet('{_files(cfg)[-1]}')""").fetchall()
    keys = {r[0] for r in rows}
    assert {"user_site", "user_customer", "user_environment", "user_team", "aws_eks_namespace"} <= keys


def test_split_rows_add_up_to_their_node(cfg):
    con = duckdb.connect()
    bad = con.execute(f"""
        with f as (select * from read_parquet('{_files(cfg)[3]}')),
        s as (select line_item_usage_start_date d, split_line_item_parent_resource_id r,
                     sum(split_line_item_split_cost + split_line_item_unused_cost) c
              from f where split_line_item_parent_resource_id is not null group by 1, 2),
        p as (select line_item_usage_start_date d, line_item_resource_id r, sum(line_item_unblended_cost) c
              from f where split_line_item_parent_resource_id is null group by 1, 2)
        select count(*) from s join p using (d, r) where abs(s.c - p.c) > 1e-6""").fetchone()[0]
    assert bad == 0


def test_prices_come_from_the_seed(cfg):
    con = duckdb.connect()
    rate = con.execute(f"""
        select any_value(line_item_unblended_rate) from read_parquet('{_files(cfg)[0]}')
        where line_item_usage_type = 'EUW3-BoxUsage:c6i.2xlarge'""").fetchone()[0]
    assert float(rate) == cfg.rate("AmazonEC2", "EUW3-BoxUsage:c6i.2xlarge")


def test_truth_file_lists_injected_incidents(cfg):
    import json

    truth = json.loads((cfg.data / "truth" / "anomalies.json").read_text())
    assert {t["id"] for t in truth} == {"gpu-left-running", "debug-logging", "pod-retry-loop", "api-polling"}
    assert all(t["injected_usd"] > 0 for t in truth)


def test_focus_export_has_focus_columns(cfg):
    import pyarrow.parquet as pq

    from flowcost import generate

    focus = generate.to_focus(pq.read_table(_files(cfg)[0]))
    assert {
        "BilledCost",
        "EffectiveCost",
        "ListCost",
        "ChargePeriodStart",
        "ServiceName",
        "SubAccountId",
        "Tags",
        "x_UsageType",
    } <= set(focus.schema.names)
    keys = {k for m in focus.column("Tags").to_pylist()[:2000] for k, _ in m}
    assert "user:site" in keys
