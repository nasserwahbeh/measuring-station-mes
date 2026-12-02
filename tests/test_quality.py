import pytest

from mes.database_manager import RunTotals
from mes.quality_analytics import ControlChart, QualityAnalytics


def run_work_orders(orders, differences):
    orders.create_production_order(9007, len(differences), "Normal")

    for difference in differences:
        orders.dispatch_next()
        orders.record_result(15.0, 15.0 + difference, difference)


def test_oee_is_the_product_of_its_three_factors(db, orders, monkeypatch):
    run_work_orders(orders, [1.0])
    totals = RunTotals(part_count=4, passed_count=3, run_seconds=80.0, elapsed_seconds=100.0)
    monkeypatch.setattr(db, "get_run_totals", lambda: totals)

    oee = QualityAnalytics(db).log_oee(1)

    assert oee.availability == pytest.approx(0.8)
    assert oee.performance == pytest.approx(0.5)
    assert oee.quality == pytest.approx(0.75)
    assert oee.overall == pytest.approx(0.3)
    assert QualityAnalytics(db).get_latest_oee() == oee


def test_totals_count_every_measured_part(db, orders):
    run_work_orders(orders, [1.0, 1.2, 3.0])
    totals = db.get_run_totals()

    assert (totals.part_count, totals.passed_count) == (3, 2)
    assert 0 <= totals.run_seconds <= totals.elapsed_seconds


def test_nothing_is_shown_before_the_first_measurement(db):
    quality = QualityAnalytics(db)

    assert quality.get_control_chart() is None
    assert quality.get_latest_oee() is None
    assert quality.log_oee(1) is None


def test_control_chart_flags_an_outlier(db, orders):
    run_work_orders(orders, [1.0] * 19 + [5.0])
    chart = QualityAnalytics(db).get_control_chart(20)

    assert chart.values[-1] == 5.0
    assert chart.outliers == [19]


def test_control_chart_keeps_only_the_latest_measurements(db, orders):
    run_work_orders(orders, [0.6, 0.7, 0.8, 0.9])

    assert QualityAnalytics(db).get_control_chart(2).values == [0.8, 0.9]


def test_values_on_the_control_limits_are_not_outliers():
    assert ControlChart([1.0, 2.0, 3.0], mean=2.0, upper_limit=3.0, lower_limit=1.0).outliers == []
