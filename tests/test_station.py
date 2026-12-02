"""The MES against the simulated PLC, over a real OPC UA connection."""
import socket
import time

import pytest

from mes.mock_plc_server import MockPLC
from mes.opcua_client import OPCUAClient, StationError, StationReading
from mes.order_manager import OrderManager
from mes.quality_analytics import QualityAnalytics
from mes.station_monitor import StationMonitor


class ScriptedClient:
    """Steps through a fixed list of station states. A result is ready in state 6."""

    def __init__(self, states):
        self._states = iter(states)
        self.dispatched = []

    def read_station(self):
        state = next(self._states)
        return StationReading(state, True, state != 0, 15.0, 16.0, 1.0, True, state == 6, 0, False, 0, 0)

    def dispatch_work_order(self, wo_id, *_):
        self.dispatched.append(wo_id)

    def send_mes_ack(self):
        pass


def find_free_port():
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return listener.getsockname()[1]


def wait_until(condition, timeout=30):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.02)
    return False


def start_plc(port, speed=20):
    plc = MockPLC(port=port, speed=speed, seed=1)
    plc.start()
    return plc


@pytest.fixture
def port():
    return find_free_port()


@pytest.fixture
def plc(port):
    mock = start_plc(port)
    yield mock
    mock.stop()


@pytest.fixture
def client(port):
    return OPCUAClient(f"opc.tcp://127.0.0.1:{port}")


@pytest.fixture
def orders(db, client):
    return OrderManager(db, client)


@pytest.fixture
def monitor(db, client, orders):
    follower = StationMonitor(client, db, orders, QualityAnalytics(db), poll_seconds=0.05, reconnect_seconds=0.2)
    yield follower
    follower.stop()


def test_reading_matches_the_plc(plc, client):
    client.connect()
    plc.write("Sensor1_mm", 15.25)
    plc.write("Fail_Count", 7)
    reading = client.read_station()
    client.disconnect()

    assert reading.state_name == "Idle"
    assert reading.is_automatic is True
    assert reading.sensor1_mm == 15.25
    assert reading.fail_count == 7


def test_unreachable_plc_is_reported(client):
    with pytest.raises(StationError):
        client.connect()

    with pytest.raises(StationError):
        client.read_station()


def test_orders_run_to_completion(db, plc, orders, monitor):
    monitor.start()
    order_id = orders.create_production_order(9007, 3, "Normal")

    assert wait_until(lambda: db.get_order_status(order_id) == "Complete")
    assert db.get_run_totals().part_count == 3
    assert wait_until(lambda: db.get_latest_oee() is not None)


def test_carrier_is_released_by_the_acknowledgement(db, plc, orders, monitor):
    """In automatic mode the PLC and the MES used to wait for each other forever."""
    monitor.start()
    order_id = orders.create_production_order(9007, 2, "Normal")

    assert wait_until(lambda: db.get_order_status(order_id) == "Complete")
    assert wait_until(lambda: plc.read("Station_Status") == 0)
    assert plc.missed_ack_count == 0


def test_cancelling_a_running_work_order_does_not_block_the_station(db, plc, orders, monitor):
    monitor.start()
    orders.create_production_order(9007, 2, "Normal")

    assert wait_until(lambda: orders.active_work_order == 1)
    assert orders.cancel_work_order(1) is True
    assert wait_until(lambda: db.get_order_status(1) == "Complete")
    assert [row["status"] == "Cancelled" for row in db.list_work_orders()] == [False, True]
    assert plc.missed_ack_count == 0


def test_monitor_reconnects_and_raises_one_alarm(db, port, orders, monitor):
    first = start_plc(port)
    monitor.start()
    assert wait_until(lambda: monitor.latest is not None)

    first.stop()
    assert wait_until(lambda: monitor.latest is None)
    time.sleep(0.6)
    order_id = orders.create_production_order(9007, 1, "Normal")

    second = start_plc(port)
    try:
        assert wait_until(lambda: db.get_order_status(order_id) == "Complete")
    finally:
        monitor.stop()
        second.stop()

    assert [alarm["error_code"] for alarm in db.list_alarms()] == ["CONNECTION_LOST"]


def test_work_order_interrupted_by_a_plc_restart_is_measured_again(db, port, orders, monitor):
    first = start_plc(port, speed=1)
    monitor.start()
    order_id = orders.create_production_order(9007, 1, "Normal")
    assert wait_until(lambda: monitor.latest is not None and monitor.latest.state != 0)
    first.stop()
    assert wait_until(lambda: monitor.latest is None)

    second = start_plc(port)
    try:
        assert wait_until(lambda: db.get_order_status(order_id) == "Complete")
    finally:
        monitor.stop()
        second.stop()

    assert db.get_run_totals().part_count == 1


def test_work_order_stopped_by_a_fault_is_measured_again(db):
    """The station reaches idle again without ever reporting a result."""
    client = ScriptedClient([0, 1, 8, 0, 1, 6, 0])
    orders = OrderManager(db, client)
    monitor = StationMonitor(client, db, orders, QualityAnalytics(db))
    orders.create_production_order(9007, 1, "Normal")

    for _ in range(7):
        monitor.poll()

    assert client.dispatched == [1, 1]
    assert [row["status"] for row in db.list_work_orders()] == ["Complete"]


def test_station_fault_raises_one_alarm(db, plc, monitor):
    plc.write("Error_Code", 2)
    plc.write("Error_Active", True)
    monitor.start()

    assert wait_until(lambda: db.list_alarms())
    time.sleep(0.3)
    assert [alarm["error_code"] for alarm in db.list_alarms()] == ["PLC_2"]
