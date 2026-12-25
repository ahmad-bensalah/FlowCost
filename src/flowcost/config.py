"""Load config.toml (or FLOWCOST_CONFIG) into a small object with resolved paths."""

from __future__ import annotations

import json
import os
import tomllib
from dataclasses import dataclass, field
from functools import cached_property
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SEED = Path(__file__).resolve().parent / "seed"


@dataclass
class Config:
    path: Path
    raw: dict = field(repr=False)

    def __getitem__(self, key: str) -> dict:
        return self.raw[key]

    def get(self, key: str, default=None):
        return self.raw.get(key, default)

    @property
    def base(self) -> Path:
        return self.path.parent

    @property
    def data(self) -> Path:
        return (self.base / self.raw["paths"]["data"]).resolve()

    @property
    def reports(self) -> Path:
        return (self.base / self.raw["paths"]["reports"]).resolve()

    @property
    def export_root(self) -> Path:
        """Local copy of the S3 Data Export layout: <prefix>/<export_name>/data/BILLING_PERIOD=YYYY-MM/."""
        return self.data / "export"

    @property
    def bronze(self) -> Path:
        return self.data / "bronze"

    @property
    def business(self) -> Path:
        return self.data / "business"

    @property
    def warehouse(self) -> Path:
        return self.data / "warehouse.duckdb"

    @property
    def sites(self) -> list[dict]:
        return self.raw["sites"]

    @property
    def plan(self) -> list[dict]:
        return self.raw.get("plan", [])

    @cached_property
    def prices(self) -> dict:
        return json.loads((SEED / "aws_prices_eu-west-3.json").read_text())

    @cached_property
    def profile(self) -> dict:
        return json.loads((SEED / "footfall_profile.json").read_text())

    def rate(self, product_code: str, usage_type: str) -> float:
        return self.prices["on_demand"][product_code][usage_type]["rate"]

    def env(self) -> dict[str, str]:
        """Environment for dbt."""
        return {
            **os.environ,
            "FLOWCOST_BRONZE": str(self.bronze),
            "FLOWCOST_WAREHOUSE": str(self.warehouse),
            "FLOWCOST_FORMAT": self.raw["source"].get("format", "cur2"),
        }


def load(path: str | os.PathLike | None = None) -> Config:
    p = Path(path or os.environ.get("FLOWCOST_CONFIG") or ROOT / "config.toml").resolve()
    with p.open("rb") as f:
        raw = tomllib.load(f)
    return Config(path=p, raw=raw)
