from datetime import datetime, timedelta

import pytest

from mes.quality_analytics import QualityAnalytics


def record(db, differential, pass_fail="Pass", cycle_seconds=10.0, started_seconds_ago=20.0):
    order_id = db.insert_production_order(9007, 1, "Normal")
    wo_id = db.insert_work_order(order_id, 9007)
    db.insert_measurement_result(wo_id, 15.0, 15.0 + differential, differential, 1.5, 0.5, pass_fail)
    started = datetime.now() - timedelta(seconds=started_seconds_ago)
    db.conn.execute(
        "UPDATE work_orders SET status = 'Complete', start_time = ?, cycle_time_s = ? WHERE wo_id = ?",
        (started.isoformat(), cycle_seconds, wo_id))
    db.conn.commit()
    return wo_id


def test_oee_is_the_product_of_its_three_factors(db):
    record(db, 1.0, "Pass", cycle_seconds=20.0, started_seconds_ago=80.0)
    wo_id = record(db, 3.0, "Fail", cycle_seconds=20.0, started_seconds_ago=40.0)

    oee = QualityAnalytics(db).compute_oee(wo_id)

    assert oee["availability"] == pytest.approx(40 / 80, abs=0.01)
    assert oee["performance"] == pytest.approx(0.5)
    assert oee["quality"] == pytest.approx(0.5)
    assert oee["oee"] == pytest.approx(0.125, abs=0.01)


def test_control_chart_is_empty_without_measurements(db):
    assert QualityAnalytics(db).get_spc_data()["values"] == []


def test_control_chart_flags_an_outlier(db):
    for _ in range(19):
        record(db, 1.0)
    record(db, 5.0)

    chart = QualityAnalytics(db).get_spc_data(n=20)

    assert chart["values"][-1] == 5.0
    assert chart["out_of_control"] == [19]
    assert chart["lcl"] <= chart["mean"] <= chart["ucl"]
