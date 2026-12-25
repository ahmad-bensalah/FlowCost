"""Read gold tables and write model outputs to the DuckDB warehouse."""

from __future__ import annotations

import duckdb
import pandas as pd


def read(cfg, sql: str) -> pd.DataFrame:
    with duckdb.connect(str(cfg.warehouse), read_only=True) as con:
        return con.execute(sql).df()


def site_daily(cfg) -> pd.DataFrame:
    df = read(
        cfg, "select d.*, s.lifecycle from gold.fct_site_daily d join silver.stg_sites s using (site) order by site, day"
    )
    df["day"] = pd.to_datetime(df["day"])
    return df


def write(cfg, table: str, df: pd.DataFrame, schema: str = "ml") -> None:
    with duckdb.connect(str(cfg.warehouse)) as con:
        con.execute(f"create schema if not exists {schema}")
        con.register("df", df)
        con.execute(f"create or replace table {schema}.{table} as select * from df")
