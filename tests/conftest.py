import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from mes.database_manager import DatabaseManager  # noqa: E402
from mes.order_manager import OrderManager  # noqa: E402


class FakeStation:
    """Records dispatched work orders where no PLC is needed."""

    def __init__(self):
        self.dispatched = []

    def dispatch_work_order(self, wo_id, upper, lower, default_diff):
        self.dispatched.append(wo_id)


@pytest.fixture
def db(tmp_path):
    manager = DatabaseManager(str(tmp_path / "mes.db"))
    yield manager
    manager.close()


@pytest.fixture
def station():
    return FakeStation()


@pytest.fixture
def orders(db, station):
    return OrderManager(db, station)
