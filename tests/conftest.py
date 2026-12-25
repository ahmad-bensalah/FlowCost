"""One small warehouse for the whole session: tests/config.test.toml (5 sites, 10 months), built in a temp folder."""

import shutil
from pathlib import Path

import pytest

from flowcost import __main__ as cli
from flowcost import config, generate, ingest

HERE = Path(__file__).parent


@pytest.fixture(scope="session")
def cfg(tmp_path_factory):
    root = tmp_path_factory.mktemp("flowcost")
    shutil.copy(HERE / "config.test.toml", root / "config.toml")
    c = config.load(root / "config.toml")
    generate.run(c)
    ingest.run(c)
    cli.dbt_build(c)
    return c


@pytest.fixture(scope="session")
def site_daily(cfg):
    from flowcost import warehouse

    return warehouse.site_daily(cfg)
