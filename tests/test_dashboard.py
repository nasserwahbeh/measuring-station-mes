from types import SimpleNamespace

import pytest
from PyQt5.QtWidgets import QApplication, QMessageBox

from mes.gui_controller import GUIController
from mes.opcua_client import StationReading
from mes.quality_analytics import QualityAnalytics

READING = StationReading(
    state=4, is_automatic=True, has_carrier=True, sensor1_mm=15.0, sensor2_mm=17.0, differential_mm=2.0,
    is_pass=False, is_measurement_done=False, error_code=0, has_error=False, pass_count=3, fail_count=1)


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def monitor():
    return SimpleNamespace(latest=None)


@pytest.fixture
def window(app, db, orders, monitor):
    dashboard = GUIController(db, orders, QualityAnalytics(db), monitor)
    yield dashboard
    dashboard.stop_refreshing()
    dashboard.close()


def test_station_values_are_shown(window, monitor):
    assert window.state_label.text() == "No connection"

    monitor.latest = READING
    window.refresh()

    assert window.state_label.text() == "Evaluating"
    assert window.difference_label.text() == "2.00 mm"
    assert window.result_label.text() == "Fail"
    assert window.count_label.text() == "3 passed, 1 failed"


def test_submitted_order_appears_in_the_history(window):
    window.quantity_input.setValue(3)
    window.submit_order()

    assert window.history_table.rowCount() == 3


def test_selection_follows_the_work_order_when_rows_move(db, window):
    window.submit_order()
    window.history_table.selectRow(0)
    window.submit_order()
    window.cancel_selected()

    assert [row["status"] for row in db.list_work_orders()] == ["Pending", "Cancelled"]


def test_history_can_be_filtered(window, orders):
    window.quantity_input.setValue(2)
    window.submit_order()
    orders.cancel_work_order(1)
    window.status_filter.setCurrentText("Cancelled")

    assert window.history_table.rowCount() == 1


def test_inconsistent_tolerances_show_a_warning(window, monkeypatch):
    warnings = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *arguments: warnings.append(arguments[-1]))
    window.lower_input.setValue(9.0)
    window.update_tolerances()

    assert len(warnings) == 1


def test_history_is_cleared_only_after_confirmation(window, monkeypatch):
    window.submit_order()
    monkeypatch.setattr(QMessageBox, "question", lambda *_: QMessageBox.No)
    window.clear_history()
    assert window.history_table.rowCount() == 1

    monkeypatch.setattr(QMessageBox, "question", lambda *_: QMessageBox.Yes)
    window.clear_history()
    assert window.history_table.rowCount() == 0
