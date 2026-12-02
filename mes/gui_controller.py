"""The dashboard: order entry, live station status, order history and control chart."""
from collections.abc import Callable
from datetime import datetime

from matplotlib.backends.backend_qt5agg import FigureCanvasQTAgg
from matplotlib.figure import Figure
from matplotlib.ticker import MaxNLocator
from PyQt5.QtCore import QTimer
from PyQt5.QtGui import QColor, QFont
from PyQt5.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from .database_manager import DatabaseManager
from .opcua_client import IDLE, StationReading
from .order_manager import LARGEST_QUANTITY, OrderManager, Tolerances
from .quality_analytics import ControlChart, QualityAnalytics
from .station_monitor import StationMonitor

REFRESH_MS = 500
PART_NUMBERS = ("9007",)
NO_VALUE = "—"

GREEN = "#2E7D32"
BLUE = "#1565C0"
AMBER = "#B26A00"
RED = "#C62828"
GREY = "#616161"

# Every other state is a carrier on the move.
STATE_COLORS = {IDLE: GREEN, 3: AMBER, 4: AMBER, 7: RED, 8: RED}

ROW_COLORS = {
    "Pending": QColor(224, 224, 224),
    "In Progress": QColor(144, 202, 249),
    "Complete": QColor(165, 214, 167),
    "Failed": QColor(239, 154, 154),
    "Cancelled": QColor(245, 245, 245),
}

HISTORY_COLUMNS = ("Work order", "Order", "Part", "Priority", "Status", "Started", "Cycle time")


def format_local_time(timestamp: str | None) -> str:
    if timestamp is None:
        return NO_VALUE

    return datetime.fromisoformat(timestamp).astimezone().strftime("%H:%M:%S")


class ControlChartCanvas(FigureCanvasQTAgg):
    def __init__(self) -> None:
        self._figure = Figure(layout="constrained")
        self._axes = self._figure.add_subplot()
        super().__init__(self._figure)

    def show_chart(self, chart: ControlChart | None) -> None:
        axes = self._axes
        axes.clear()

        if chart is None:
            axes.text(0.5, 0.5, "No measurements yet", ha="center", va="center", transform=axes.transAxes, color=GREY)
            axes.set_axis_off()
        else:
            axes.set_axis_on()
            positions = range(1, len(chart.values) + 1)
            axes.plot(positions, chart.values, "o-", color=BLUE, markersize=4, linewidth=1)
            axes.plot([index + 1 for index in chart.outliers], [chart.values[index] for index in chart.outliers],
                      "o", color=RED, markersize=8)
            axes.axhline(chart.mean, color=BLUE, linewidth=1, label=f"Mean {chart.mean:.2f}")
            axes.axhline(chart.upper_limit, color=RED, linestyle="--", linewidth=1,
                         label=f"Upper limit {chart.upper_limit:.2f}")
            axes.axhline(chart.lower_limit, color=RED, linestyle="--", linewidth=1,
                         label=f"Lower limit {chart.lower_limit:.2f}")
            axes.xaxis.set_major_locator(MaxNLocator(integer=True))
            axes.set_xlabel("Measurement")
            axes.set_ylabel("Difference (mm)")
            axes.legend(fontsize="x-small", loc="upper left")

        self.draw_idle()


class GUIController(QMainWindow):
    """Only reads what the station monitor and the database hold, so it never waits for the PLC."""

    def __init__(
        self,
        db: DatabaseManager,
        orders: OrderManager,
        quality: QualityAnalytics,
        monitor: StationMonitor | None,
    ) -> None:
        super().__init__()
        self._db = db
        self._orders = orders
        self._quality = quality
        self._monitor = monitor
        self._shown_rows: list[tuple[object, ...]] | None = None
        self._shown_values: list[float] | None = None

        self.setWindowTitle("Measuring Station MES")
        self.setMinimumSize(1100, 700)
        content = QWidget()
        self.setCentralWidget(content)
        grid = QGridLayout(content)
        grid.setSpacing(8)
        grid.addWidget(self._build_order_entry(), 0, 0)
        grid.addWidget(self._build_status(), 0, 1)
        grid.addWidget(self._build_history(), 1, 0)
        grid.addWidget(self._build_control_chart(), 1, 1)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)

        self.refresh()
        self._timer = QTimer(self)
        self._timer.timeout.connect(self.refresh)
        self._timer.start(REFRESH_MS)

    # Layout

    def _build_order_entry(self) -> QGroupBox:
        tolerances = Tolerances()
        self.part_input = QComboBox()
        self.part_input.addItems(PART_NUMBERS)
        self.quantity_input = QSpinBox()
        self.quantity_input.setRange(1, LARGEST_QUANTITY)
        self.priority_input = QComboBox()
        self.priority_input.addItems(["Normal", "High", "Low"])
        self.upper_input = self._build_tolerance_input(tolerances.upper)
        self.default_input = self._build_tolerance_input(tolerances.default)
        self.lower_input = self._build_tolerance_input(tolerances.lower)

        form = QFormLayout()
        form.addRow("Part number:", self.part_input)
        form.addRow("Quantity:", self.quantity_input)
        form.addRow("Priority:", self.priority_input)
        form.addRow(self._build_button("Submit order", self.submit_order))
        form.addRow(self._build_divider())
        form.addRow("Upper limit:", self.upper_input)
        form.addRow("Expected difference:", self.default_input)
        form.addRow("Lower limit:", self.lower_input)
        form.addRow(self._build_button("Update tolerances", self.update_tolerances))

        group = QGroupBox("Order entry")
        group.setLayout(form)
        return group

    def _build_status(self) -> QGroupBox:
        self.state_label = self._build_value(14)
        self.mode_label = self._build_value()
        self.carrier_label = self._build_value()
        self.fault_label = self._build_value()
        self.sensor1_label = self._build_value()
        self.sensor2_label = self._build_value()
        self.difference_label = self._build_value()
        self.result_label = self._build_value(12)
        self.count_label = self._build_value()
        self.availability_label = self._build_value()
        self.performance_label = self._build_value()
        self.quality_label = self._build_value()
        self.oee_label = self._build_value(14)

        form = QFormLayout()
        form.addRow("State:", self.state_label)
        form.addRow("Mode:", self.mode_label)
        form.addRow("Carrier:", self.carrier_label)
        form.addRow("Fault:", self.fault_label)
        form.addRow(self._build_divider())
        form.addRow("Sensor 1:", self.sensor1_label)
        form.addRow("Sensor 2:", self.sensor2_label)
        form.addRow("Difference:", self.difference_label)
        form.addRow("Last result:", self.result_label)
        form.addRow("Parts:", self.count_label)
        form.addRow(self._build_divider())
        form.addRow("Availability:", self.availability_label)
        form.addRow("Performance:", self.performance_label)
        form.addRow("Quality:", self.quality_label)
        form.addRow("OEE:", self.oee_label)

        group = QGroupBox("Station")
        group.setLayout(form)
        return group

    def _build_history(self) -> QGroupBox:
        self.status_filter = QComboBox()
        self.status_filter.addItems(["All", *ROW_COLORS])
        self.status_filter.currentTextChanged.connect(self.refresh)

        self.history_table = QTableWidget(0, len(HISTORY_COLUMNS))
        self.history_table.setHorizontalHeaderLabels(HISTORY_COLUMNS)
        self.history_table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.history_table.verticalHeader().hide()
        self.history_table.verticalHeader().setDefaultSectionSize(24)
        # Windows gives tables a larger font than the rest of the window.
        font = QFont(self.font().family(), self.font().pointSize())
        self.history_table.setFont(font)
        self.history_table.horizontalHeader().setFont(font)
        self.history_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.history_table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.history_table.setEditTriggers(QAbstractItemView.NoEditTriggers)

        actions = QHBoxLayout()
        actions.addWidget(QLabel("Status:"))
        actions.addWidget(self.status_filter)
        actions.addStretch()
        actions.addWidget(self._build_button("Cancel selected", self.cancel_selected))
        actions.addWidget(self._build_button("Clear history", self.clear_history))

        layout = QVBoxLayout()
        layout.addLayout(actions)
        layout.addWidget(self.history_table)
        group = QGroupBox("Work orders")
        group.setLayout(layout)
        return group

    def _build_control_chart(self) -> QGroupBox:
        self._chart_canvas = ControlChartCanvas()
        layout = QVBoxLayout()
        layout.addWidget(self._chart_canvas)
        group = QGroupBox("Control chart")
        group.setLayout(layout)
        return group

    @staticmethod
    def _build_tolerance_input(value: float) -> QDoubleSpinBox:
        field = QDoubleSpinBox()
        field.setRange(0.01, 50.0)
        field.setDecimals(2)
        field.setSingleStep(0.1)
        field.setSuffix(" mm")
        field.setValue(value)
        return field

    @staticmethod
    def _build_button(text: str, action: Callable[[], None]) -> QPushButton:
        button = QPushButton(text)
        button.clicked.connect(lambda: action())
        return button

    @staticmethod
    def _build_value(bold_size: int | None = None) -> QLabel:
        label = QLabel(NO_VALUE)

        if bold_size:
            label.setFont(QFont(label.font().family(), bold_size, QFont.Bold))

        return label

    @staticmethod
    def _build_divider() -> QFrame:
        divider = QFrame()
        divider.setFrameShape(QFrame.HLine)
        return divider

    # Actions

    def submit_order(self) -> None:
        quantity = self.quantity_input.value()
        order_id = self._orders.create_production_order(
            int(self.part_input.currentText()), quantity, self.priority_input.currentText())
        self._show_message(f"Order {order_id} submitted, {quantity} to measure")
        self.refresh()

    def update_tolerances(self) -> None:
        try:
            tolerances = Tolerances(self.upper_input.value(), self.default_input.value(), self.lower_input.value())
        except ValueError as error:
            QMessageBox.warning(self, "Tolerances not changed", str(error))
            return

        self._orders.set_tolerances(tolerances)
        self._show_message("Tolerances apply from the next work order")

    def cancel_selected(self) -> None:
        wo_id = self._get_selected_work_order()

        if wo_id is None:
            self._show_message("Select a work order first")
        elif self._orders.cancel_work_order(wo_id):
            self._show_message(f"Work order {wo_id} cancelled")
        else:
            self._show_message(f"Work order {wo_id} is already finished")

        self.refresh()

    def clear_history(self) -> None:
        answer = QMessageBox.question(
            self, "Clear history?", "This permanently deletes every order, measurement, alarm and OEE value.")

        if answer == QMessageBox.Yes:
            self._orders.clear_history()
            self.refresh()

    # Refresh

    def stop_refreshing(self) -> None:
        self._timer.stop()

    def refresh(self) -> None:
        self._show_station()
        self._show_oee()
        self._show_history()
        self._show_control_chart()

    def _show_message(self, text: str) -> None:
        self.statusBar().showMessage(text, 5000)

    def _show_station(self) -> None:
        if self._monitor is None:
            self._set_colored(self.state_label, "Offline", GREY)
            return

        reading = self._monitor.latest

        if reading is None:
            self._set_colored(self.state_label, "No connection", RED)
            return

        self._set_colored(self.state_label, reading.state_name, STATE_COLORS.get(reading.state, BLUE))
        self.mode_label.setText("Automatic" if reading.is_automatic else "Manual")
        self.carrier_label.setText("Present" if reading.has_carrier else "None")
        self.fault_label.setText(f"Code {reading.error_code}" if reading.has_error else "None")
        self._show_measurement(reading)

    def _show_measurement(self, reading: StationReading) -> None:
        self.count_label.setText(f"{reading.pass_count} passed, {reading.fail_count} failed")

        if reading.pass_count + reading.fail_count == 0:
            return

        self.sensor1_label.setText(f"{reading.sensor1_mm:.2f} mm")
        self.sensor2_label.setText(f"{reading.sensor2_mm:.2f} mm")
        self.difference_label.setText(f"{reading.differential_mm:.2f} mm")
        self._set_colored(self.result_label, "Pass" if reading.is_pass else "Fail", GREEN if reading.is_pass else RED)

    def _show_oee(self) -> None:
        oee = self._quality.get_latest_oee()
        self.availability_label.setText(f"{oee.availability:.1%}" if oee else NO_VALUE)
        self.performance_label.setText(f"{oee.performance:.1%}" if oee else NO_VALUE)
        self.quality_label.setText(f"{oee.quality:.1%}" if oee else NO_VALUE)
        self.oee_label.setText(f"{oee.overall:.1%}" if oee else NO_VALUE)

    def _show_history(self) -> None:
        status = self.status_filter.currentText()
        work_orders = self._db.list_work_orders(None if status == "All" else status)
        rows = [tuple(work_order) for work_order in work_orders]

        if rows == self._shown_rows:
            return

        # New rows arrive at the top, so the selection follows the work order and not its position.
        selected = self._get_selected_work_order()
        self._shown_rows = rows
        self.history_table.clearSelection()
        self.history_table.setRowCount(len(work_orders))

        for row, work_order in enumerate(work_orders):
            cycle_seconds = work_order["cycle_time_s"]
            texts = (
                work_order["wo_id"], work_order["order_id"], work_order["part_number"], work_order["priority"],
                work_order["status"], format_local_time(work_order["start_time"]),
                NO_VALUE if cycle_seconds is None else f"{cycle_seconds:.1f} s",
            )

            for column, text in enumerate(texts):
                item = QTableWidgetItem(str(text))
                item.setBackground(ROW_COLORS[work_order["status"]])
                self.history_table.setItem(row, column, item)

            if work_order["wo_id"] == selected:
                self.history_table.selectRow(row)

    def _show_control_chart(self) -> None:
        chart = self._quality.get_control_chart()
        values = chart.values if chart else []

        if values != self._shown_values:
            self._shown_values = values
            self._chart_canvas.show_chart(chart)

    def _get_selected_work_order(self) -> int | None:
        selected = self.history_table.selectionModel().selectedRows()
        return int(self.history_table.item(selected[0].row(), 0).text()) if selected else None

    @staticmethod
    def _set_colored(label: QLabel, text: str, color: str) -> None:
        label.setText(text)
        label.setStyleSheet(f"color: {color}")
