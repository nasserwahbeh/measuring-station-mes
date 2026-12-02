import os

import pytest

from mes.database_manager import DatabaseManager
from mes.order_manager import OrderManager

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


class FakeStation:
    """Stands in for OPCUAClient where no PLC is needed."""

    def __init__(self):
        self.connected = True
        self.is_idle = True
        self.dispatched = []
        self.ack_count = 0

    def is_station_idle(self):
        return self.is_idle

    def dispatch_work_order(self, wo_id, upper_limit, lower_limit, default_diff):
        self.dispatched.append(wo_id)
        return True

    def send_mes_ack(self):
        self.ack_count += 1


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
