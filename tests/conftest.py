import os
import tempfile

# Before any import of app.config: the tests never touch your own data.
os.environ["DATA_DIR"] = tempfile.mkdtemp(prefix="recon-")

import pytest

from app import simulate, store
from app.agent import investigate
from app.config import load
from app.offline import Offline
from app.tools import Case


@pytest.fixture(scope="session")
def files():
    simulate.build(seed=5, payments=600)
    return load()


@pytest.fixture(scope="session")
def solved(files):
    case = Case(*files)
    assert investigate(case, Offline(), say=lambda _: None)
    return case


@pytest.fixture
def case(files):
    return Case(*files)


@pytest.fixture
def run(solved):
    store.LOG.unlink(missing_ok=True)
    return store.save(solved, Offline())
