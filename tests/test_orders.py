import pytest


def work_order_statuses(db):
    return [row["status"] for row in db.conn.execute("SELECT status FROM work_orders ORDER BY wo_id")]


def test_order_becomes_one_work_order_per_unit(db, orders):
    orders.create_production_order(9007, 3, "Normal")

    assert work_order_statuses(db) == ["Pending"] * 3


@pytest.mark.parametrize("quantity, priority", [(0, "Normal"), (101, "Normal"), (1, "Urgent")])
def test_invalid_orders_are_rejected(db, orders, quantity, priority):
    with pytest.raises(ValueError):
        orders.create_production_order(9007, quantity, priority)

    assert work_order_statuses(db) == []


def test_dispatch_follows_priority_then_age(orders, station):
    orders.create_production_order(9007, 1, "Low")
    orders.create_production_order(9007, 2, "Normal")
    orders.create_production_order(9007, 1, "High")

    while orders.try_dispatch():
        orders.on_measurement_complete(15.0, 16.0, 1.0, True)

    assert station.dispatched == [4, 2, 3, 1]


def test_nothing_is_dispatched_while_the_station_is_busy(orders, station):
    orders.create_production_order(9007, 1, "Normal")
    station.is_idle = False

    assert orders.try_dispatch() is False
    assert station.dispatched == []


def test_only_one_work_order_runs_at_a_time(orders, station):
    orders.create_production_order(9007, 2, "Normal")

    assert orders.try_dispatch() is True
    assert orders.try_dispatch() is False
    assert station.dispatched == [1]


def test_result_is_stored_and_acknowledged(db, orders, station):
    orders.create_production_order(9007, 1, "Normal")
    orders.try_dispatch()
    orders.on_measurement_complete(15.0, 18.0, 3.0, False)

    assert work_order_statuses(db) == ["Failed"]
    assert db.get_recent_measurements()[0]["pass_fail"] == "Fail"
    assert station.ack_count == 1


def test_order_completes_only_after_its_last_work_order(db, orders):
    order_id = orders.create_production_order(9007, 2, "Normal")

    orders.try_dispatch()
    orders.on_measurement_complete(15.0, 16.0, 1.0, True)
    assert db.get_production_order(order_id)["status"] == "In Progress"

    orders.try_dispatch()
    orders.on_measurement_complete(15.0, 16.0, 1.0, True)
    assert db.get_production_order(order_id)["status"] == "Complete"


def test_cancelling_frees_the_queue_but_keeps_finished_work(db, orders):
    orders.create_production_order(9007, 2, "Normal")
    orders.try_dispatch()
    orders.on_measurement_complete(15.0, 16.0, 1.0, True)
    orders.try_dispatch()

    orders.cancel_work_order(1)
    orders.cancel_work_order(2)

    assert work_order_statuses(db) == ["Complete", "Cancelled"]
    assert orders.current_wo_id is None


@pytest.mark.parametrize("upper, lower, default", [(1.0, 0.5, 1.0), (1.5, 1.0, 1.0), (1.5, 0, 1.0)])
def test_inconsistent_tolerances_are_rejected(orders, upper, lower, default):
    with pytest.raises(ValueError):
        orders.set_tolerances(upper, lower, default)
