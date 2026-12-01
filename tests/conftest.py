import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import advertiser  # noqa: E402
import publisher  # noqa: E402
import world  # noqa: E402

ROWS = 300_000


def _make(tmp: Path, **kw) -> Path:
    world.build(tmp, rows=ROWS, seed=42, **kw)
    publisher.run(tmp)
    advertiser.run(tmp)
    return tmp


@pytest.fixture(scope="session")
def data(tmp_path_factory) -> Path:
    """Default world: dirty logs, purchases confounded with viewing interest."""
    return _make(tmp_path_factory.mktemp("default"))


@pytest.fixture(scope="session")
def data_random(tmp_path_factory) -> Path:
    """Exposure as good as random: purchases do not depend on viewing interest."""
    return _make(tmp_path_factory.mktemp("random"), confounding=False)


@pytest.fixture(scope="session")
def data_clean_logs(tmp_path_factory) -> Path:
    tmp = tmp_path_factory.mktemp("clean")
    world.build(tmp, rows=ROWS, seed=42, clean_logs=True)
    return tmp
