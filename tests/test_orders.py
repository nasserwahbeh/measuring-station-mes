import pytest

from mes.opcua_client import StationError
from mes.order_manager import Tolerances


def list_statuses(db):
    return [work_order["status"] for work_order in reversed(db.list_work_orders())]


def test_order_becomes_one_work_order_per_unit(db, orders):
    orders.create_production_order(9007, 3, "Normal")

    assert list_statuses(db) == ["Pending"] * 3


@pytest.mark.parametrize("quantity, priority", [(0, "Normal"), (101, "Normal"), (1, "Urgent")])
def test_invalid_orders_are_rejected(db, orders, quantity, priority):
    with pytest.raises(ValueError):
        orders.create_production_order(9007, quantity, priority)

    assert list_statuses(db) == []


def test_dispatch_follows_priority_then_age(orders, station):
    orders.create_production_order(9007, 1, "Low")
    orders.create_production_order(9007, 2, "Normal")
    orders.create_production_order(9007, 1, "High")

    while orders.dispatch_next():
        orders.record_result(15.0, 16.0, 1.0)

    assert station.dispatched == [4, 2, 3, 1]


def test_only_one_work_order_runs_at_a_time(orders, station):
    orders.create_production_order(9007, 2, "Normal")

    assert orders.dispatch_next() == 1
    assert orders.dispatch_next() is None
    assert station.dispatched == [1]


def test_work_order_stays_queued_when_the_station_does_not_answer(db, orders, station, monkeypatch):
    def fail(*_):
        raise StationError("unreachable")

    orders.create_production_order(9007, 1, "Normal")
    monkeypatch.setattr(station, "dispatch_work_order", fail)

    with pytest.raises(StationError):
        orders.dispatch_next()

    assert list_statuses(db) == ["Pending"]
    assert orders.active_work_order is None


@pytest.mark.parametrize(
    "difference, status", [(0.49, "Failed"), (0.5, "Complete"), (1.5, "Complete"), (1.51, "Failed")])
def test_limits_belong_to_the_accepted_range(db, orders, difference, status):
    orders.create_production_order(9007, 1, "Normal")
    orders.dispatch_next()
    orders.record_result(15.0, 15.0 + difference, difference)

    assert list_statuses(db) == [status]


def test_new_tolerances_do_not_affect_a_running_work_order(db, orders):
    orders.create_production_order(9007, 2, "Normal")
    orders.dispatch_next()
    orders.set_tolerances(Tolerances(upper=4.0, default=3.0, lower=2.0))
    orders.record_result(15.0, 16.0, 1.0)
    orders.dispatch_next()
    orders.record_result(15.0, 16.0, 1.0)

    assert list_statuses(db) == ["Complete", "Failed"]


def test_order_completes_only_after_its_last_work_order(db, orders):
    order_id = orders.create_production_order(9007, 2, "Normal")

    orders.dispatch_next()
    orders.record_result(15.0, 16.0, 1.0)
    assert db.get_order_status(order_id) == "In Progress"

    orders.dispatch_next()
    orders.record_result(15.0, 16.0, 1.0)
    assert db.get_order_status(order_id) == "Complete"


def test_finished_work_cannot_be_cancelled(db, orders):
    orders.create_production_order(9007, 2, "Normal")
    orders.dispatch_next()
    orders.record_result(15.0, 16.0, 1.0)
    orders.dispatch_next()

    assert orders.cancel_work_order(1) is False
    assert orders.cancel_work_order(2) is True
    assert list_statuses(db) == ["Complete", "Cancelled"]
    assert orders.record_result(15.0, 16.0, 1.0) is None


def test_interrupted_work_is_queued_again(db, orders):
    orders.create_production_order(9007, 2, "Normal")
    orders.dispatch_next()

    assert db.requeue_interrupted_work_orders() == 1
    assert list_statuses(db) == ["Pending", "Pending"]


@pytest.mark.parametrize("upper, default, lower", [(1.0, 1.0, 0.5), (1.5, 1.0, 1.0), (1.5, 1.0, 0.0)])
def test_inconsistent_tolerances_are_rejected(upper, default, lower):
    with pytest.raises(ValueError):
        Tolerances(upper, default, lower)
