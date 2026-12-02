"""The dashboard against the simulated PLC, over a real OPC UA connection."""
import socket
import time

import pytest
from PyQt5.QtWidgets import QApplication

from mes.gui_controller import GUIController
from mes.mock_plc_server import MockPLC
from mes.opcua_client import READ_NODES, OPCUAClient
from mes.order_manager import OrderManager
from mes.quality_analytics import QualityAnalytics


def find_free_port():
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return listener.getsockname()[1]


def wait_until(app, condition, timeout=30):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        app.processEvents()
        if condition():
            return True
        time.sleep(0.01)
    return False


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def plc():
    mock = MockPLC(port=find_free_port(), speed=20, seed=1)
    mock.start()
    yield mock
    mock.stop()


@pytest.fixture
def client(plc):
    opcua = OPCUAClient(plc.endpoint)
    opcua.connect()
    yield opcua
    if opcua.connected:
        opcua.disconnect()


@pytest.fixture
def window(app, db, client):
    dashboard = GUIController(db, client, OrderManager(db, client), QualityAnalytics(db))
    dashboard.poll_timer.setInterval(50)
    yield dashboard
    dashboard.stop_polling()
    dashboard.close()


def test_every_value_the_dashboard_shows_is_readable(client):
    data = client.read_all()

    assert data["Station_Status_Str"] == "Idle"
    assert [name for name in READ_NODES if data[name] is None] == []


def test_orders_run_to_completion(app, db, plc, window):
    order_id = window.order_mgr.create_production_order(9007, 3, "Normal")

    assert wait_until(app, lambda: db.get_production_order(order_id)["status"] == "Complete")
    assert db.get_measurement_stats()["total"] == 3
    assert db.get_latest_oee() is not None


def test_carrier_is_released_by_the_acknowledgement(app, db, plc, window):
    """In automatic mode the PLC and the MES used to wait for each other forever."""
    order_id = window.order_mgr.create_production_order(9007, 2, "Normal")

    assert wait_until(app, lambda: db.get_production_order(order_id)["status"] == "Complete")
    assert wait_until(app, window.opcua.is_station_idle)
    assert plc.missed_acks == 0


def test_lost_connection_raises_one_alarm(app, db, window):
    window.opcua.nodes.clear()

    assert wait_until(app, lambda: window.state_label.text() == "COMM ERROR")
    wait_until(app, lambda: False, timeout=0.5)
    assert [alarm["error_code"] for alarm in db.get_recent_alarms()] == ["OPCUA_TIMEOUT"]
