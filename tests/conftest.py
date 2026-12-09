import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import db, kbstore  # noqa: E402


@pytest.fixture()
def session():
    db.init_engine("sqlite://")           # database in-memory baru untuk tiap tes
    with db.session_scope() as s:
        kbstore.bootstrap(s)
        yield s
