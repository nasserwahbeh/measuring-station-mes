"""
GUIController Module
PyQt5 GUI for the MES application.
Layout: 2x2 grid — Order Entry | Station Status & OEE
                    Order History | SPC Chart
"""
from matplotlib.backends.backend_qt5agg import FigureCanvasQTAgg as FigureCanvas
from matplotlib.figure import Figure
from PyQt5.QtCore import QTimer
from PyQt5.QtGui import QColor, QFont
from PyQt5.QtWidgets import (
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
from .opcua_client import OPCUAClient
from .order_manager import OrderManager
from .quality_analytics import QualityAnalytics

STATUS_COLORS = {
    "Idle": "#4CAF50",
    "Carrier_Incoming": "#2196F3",
    "RFID_Reading": "#2196F3",
    "Measuring": "#FFC107",
    "Evaluating": "#FFC107",
    "RFID_Writing": "#2196F3",
    "Releasing": "#2196F3",
    "Error": "#F44336",
    "E_Stop": "#F44336",
}

WO_STATUS_COLORS = {
    "Pending": QColor(200, 200, 200),
    "In Progress": QColor(144, 202, 249),
    "Complete": QColor(165, 214, 167),
    "Failed": QColor(239, 154, 154),
    "Cancelled": QColor(224, 224, 224),
}


class SPCCanvas(FigureCanvas):
    def __init__(self, parent=None):
        self.fig = Figure(figsize=(5, 2.5), dpi=100)
        self.ax = self.fig.add_subplot(111)
        super().__init__(self.fig)
        self.fig.tight_layout(pad=2)

    def update_chart(self, spc_data):
        self.ax.clear()
        values = spc_data["values"]
        if not values:
            self.ax.text(0.5, 0.5, "No data", ha='center', va='center',
                         transform=self.ax.transAxes, fontsize=12, color='gray')
            self.draw()
            return

        x = list(range(len(values)))
        self.ax.plot(x, values, 'o-', color='#1976D2', markersize=4, linewidth=1)

        for i in spc_data["out_of_control"]:
            self.ax.plot(i, values[i], 'o', color='#F44336', markersize=8, zorder=5)

        self.ax.axhline(y=spc_data["mean"], color='#1976D2', linestyle='-', linewidth=1, label=f'Mean={spc_data["mean"]:.2f}')
        self.ax.axhline(y=spc_data["ucl"], color='#F44336', linestyle='--', linewidth=1, label=f'UCL={spc_data["ucl"]:.2f}')
        self.ax.axhline(y=spc_data["lcl"], color='#F44336', linestyle='--', linewidth=1, label=f'LCL={spc_data["lcl"]:.2f}')

        self.ax.set_xlabel("Measurement #", fontsize=9)
        self.ax.set_ylabel("Differential (mm)", fontsize=9)
        self.ax.set_title("SPC Control Chart", fontsize=10, fontweight='bold')
        self.ax.legend(fontsize=7, loc='upper right')
        self.ax.tick_params(labelsize=8)
        self.fig.tight_layout(pad=2)
        self.draw()


class GUIController(QMainWindow):
    def __init__(self, db: DatabaseManager, opcua: OPCUAClient,
                 order_mgr: OrderManager, quality: QualityAnalytics):
        super().__init__()
        self.db = db
        self.opcua = opcua
        self.order_mgr = order_mgr
        self.quality = quality

        self._last_measurement_done = False
        self._is_comm_lost = False

        self.setWindowTitle("MES — Measuring Station")
        self.setMinimumSize(1100, 700)

        central = QWidget()
        self.setCentralWidget(central)
        grid = QGridLayout(central)
        grid.setSpacing(8)

        grid.addWidget(self._build_order_entry(), 0, 0)
        grid.addWidget(self._build_status_panel(), 0, 1)
        grid.addWidget(self._build_order_history(), 1, 0)
        grid.addWidget(self._build_spc_panel(), 1, 1)

        self.poll_timer = QTimer()
        self.poll_timer.timeout.connect(self._poll_plc)
        self.poll_timer.start(1000)

        self.table_timer = QTimer()
        self.table_timer.timeout.connect(self._refresh_order_table)
        self.table_timer.start(2000)

        self._refresh_order_table()
        self._refresh_spc()

    def _build_order_entry(self):
        group = QGroupBox("Order Entry")
        layout = QFormLayout()

        self.part_combo = QComboBox()
        self.part_combo.addItems(["9007"])
        layout.addRow("Part Number:", self.part_combo)

        self.qty_spin = QSpinBox()
        self.qty_spin.setRange(1, 100)
        self.qty_spin.setValue(1)
        layout.addRow("Quantity:", self.qty_spin)

        self.priority_combo = QComboBox()
        self.priority_combo.addItems(["Normal", "High", "Low"])
        layout.addRow("Priority:", self.priority_combo)

        layout.addRow(QLabel(""))
        layout.addRow(QLabel("Tolerance Settings:"))

        self.upper_spin = QDoubleSpinBox()
        self.upper_spin.setRange(0.01, 50.0)
        self.upper_spin.setValue(1.5)
        self.upper_spin.setDecimals(2)
        self.upper_spin.setSingleStep(0.1)
        self.upper_spin.setSuffix(" mm")
        layout.addRow("Upper Limit:", self.upper_spin)

        self.default_spin = QDoubleSpinBox()
        self.default_spin.setRange(0.01, 50.0)
        self.default_spin.setValue(1.0)
        self.default_spin.setDecimals(2)
        self.default_spin.setSingleStep(0.1)
        self.default_spin.setSuffix(" mm")
        layout.addRow("Default Diff:", self.default_spin)

        self.lower_spin = QDoubleSpinBox()
        self.lower_spin.setRange(0.01, 50.0)
        self.lower_spin.setValue(0.5)
        self.lower_spin.setDecimals(2)
        self.lower_spin.setSingleStep(0.1)
        self.lower_spin.setSuffix(" mm")
        layout.addRow("Lower Limit:", self.lower_spin)

        btn_layout = QHBoxLayout()

        submit_btn = QPushButton("Submit Order")
        submit_btn.clicked.connect(self._on_submit_order)
        btn_layout.addWidget(submit_btn)

        cancel_btn = QPushButton("Cancel Selected")
        cancel_btn.clicked.connect(self._on_cancel_order)
        btn_layout.addWidget(cancel_btn)

        tolerance_btn = QPushButton("Update Tolerances")
        tolerance_btn.clicked.connect(self._on_update_tolerances)
        btn_layout.addWidget(tolerance_btn)

        reset_btn = QPushButton("Reset History")
        reset_btn.clicked.connect(self._on_reset_history)
        btn_layout.addWidget(reset_btn)

        layout.addRow(btn_layout)
        group.setLayout(layout)
        return group

    def _build_status_panel(self):
        group = QGroupBox("Station Status && OEE")
        layout = QVBoxLayout()

        status_layout = QFormLayout()

        self.state_label = QLabel("—")
        self.state_label.setFont(QFont("Arial", 14, QFont.Bold))
        status_layout.addRow("State:", self.state_label)

        self.mode_label = QLabel("—")
        status_layout.addRow("Mode:", self.mode_label)

        self.carrier_label = QLabel("—")
        status_layout.addRow("Carrier:", self.carrier_label)

        layout.addLayout(status_layout)

        line = QFrame()
        line.setFrameShape(QFrame.HLine)
        layout.addWidget(line)

        meas_layout = QFormLayout()
        self.sensor1_label = QLabel("—")
        self.sensor2_label = QLabel("—")
        self.diff_label = QLabel("—")
        self.result_label = QLabel("—")
        self.result_label.setFont(QFont("Arial", 12, QFont.Bold))

        meas_layout.addRow("Sensor 1:", self.sensor1_label)
        meas_layout.addRow("Sensor 2:", self.sensor2_label)
        meas_layout.addRow("Differential:", self.diff_label)
        meas_layout.addRow("Result:", self.result_label)
        layout.addLayout(meas_layout)

        line2 = QFrame()
        line2.setFrameShape(QFrame.HLine)
        layout.addWidget(line2)

        oee_layout = QFormLayout()
        self.avail_label = QLabel("—")
        self.perf_label = QLabel("—")
        self.qual_label = QLabel("—")
        self.oee_label = QLabel("—")
        self.oee_label.setFont(QFont("Arial", 14, QFont.Bold))

        oee_layout.addRow("Availability:", self.avail_label)
        oee_layout.addRow("Performance:", self.perf_label)
        oee_layout.addRow("Quality:", self.qual_label)
        oee_layout.addRow("OEE:", self.oee_label)
        layout.addLayout(oee_layout)

        count_layout = QHBoxLayout()
        self.pass_count_label = QLabel("Pass: 0")
        self.fail_count_label = QLabel("Fail: 0")
        count_layout.addWidget(self.pass_count_label)
        count_layout.addWidget(self.fail_count_label)
        layout.addLayout(count_layout)

        layout.addStretch()
        group.setLayout(layout)
        return group

    def _build_order_history(self):
        group = QGroupBox("Order History")
        layout = QVBoxLayout()

        filter_layout = QHBoxLayout()
        self.status_filter = QComboBox()
        self.status_filter.addItems(["All", "Pending", "In Progress", "Complete", "Failed", "Cancelled"])
        self.status_filter.currentTextChanged.connect(self._refresh_order_table)
        filter_layout.addWidget(QLabel("Status:"))
        filter_layout.addWidget(self.status_filter)
        filter_layout.addStretch()
        layout.addLayout(filter_layout)

        self.order_table = QTableWidget()
        self.order_table.setColumnCount(7)
        self.order_table.setHorizontalHeaderLabels([
            "WO ID", "Order ID", "Part #", "Priority", "Status", "Start", "Cycle Time"
        ])
        self.order_table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.order_table.setSelectionBehavior(QTableWidget.SelectRows)
        self.order_table.setEditTriggers(QTableWidget.NoEditTriggers)
        layout.addWidget(self.order_table)

        group.setLayout(layout)
        return group

    def _build_spc_panel(self):
        group = QGroupBox("SPC Control Chart")
        layout = QVBoxLayout()
        self.spc_canvas = SPCCanvas()
        layout.addWidget(self.spc_canvas)
        group.setLayout(layout)
        return group

    # ── Actions ──

    def _on_submit_order(self):
        part = int(self.part_combo.currentText())
        qty = self.qty_spin.value()
        priority = self.priority_combo.currentText()

        try:
            order_id = self.order_mgr.create_production_order(part, qty, priority)
            self._refresh_order_table()
            self.statusBar().showMessage(f"Created order {order_id} ({qty} units)", 5000)
        except Exception as e:
            QMessageBox.warning(self, "Error", str(e))

    def _on_cancel_order(self):
        row = self.order_table.currentRow()
        if row < 0:
            QMessageBox.information(self, "Info", "Select a work order to cancel")
            return
        wo_id = int(self.order_table.item(row, 0).text())
        status = self.order_table.item(row, 4).text()
        if status not in ("Pending", "In Progress"):
            QMessageBox.warning(self, "Warning", "Can only cancel Pending or In Progress orders")
            return
        self.order_mgr.cancel_work_order(wo_id)
        self._refresh_order_table()

    def _on_update_tolerances(self):
        upper = self.upper_spin.value()
        default = self.default_spin.value()
        lower = self.lower_spin.value()

        if not (upper > default > lower > 0):
            QMessageBox.warning(self, "Validation Error",
                                "Must satisfy: Upper > Default > Lower > 0")
            return

        reply = QMessageBox.question(
            self, "Confirm",
            f"Update tolerances?\nUpper: {upper} mm\nDefault: {default} mm\nLower: {lower} mm",
            QMessageBox.Yes | QMessageBox.No
        )
        if reply == QMessageBox.Yes:
            self.order_mgr.set_tolerances(upper, lower, default)
            if self.opcua.connected:
                self.opcua.write_tolerance_limits(upper, lower, default)
            self.statusBar().showMessage("Tolerances updated", 3000)

    def _on_reset_history(self):
        reply = QMessageBox.question(
            self, "Confirm Reset",
            "Are you sure you want to reset the order history?\nThis will delete all orders, measurements, and OEE data.",
            QMessageBox.Yes | QMessageBox.No
        )
        if reply == QMessageBox.Yes:
            self.order_mgr.current_wo_id = None
            self.db.clear_history()
            self._refresh_order_table()
            self._refresh_spc()
            self.statusBar().showMessage("Order history cleared", 5000)

    # ── Polling & Refresh ──

    def stop_polling(self):
        self.poll_timer.stop()
        self.table_timer.stop()

    def _poll_plc(self):
        if not self.opcua.connected:
            self.state_label.setText("DISCONNECTED")
            self.state_label.setStyleSheet("color: gray")
            return

        try:
            data = self.opcua.read_all()
        except Exception as e:
            self.state_label.setText("COMM ERROR")
            self.state_label.setStyleSheet("color: red")
            if not self._is_comm_lost:
                self.db.insert_alarm("OPCUA_TIMEOUT", str(e), "Critical")
            self._is_comm_lost = True
            return

        self._is_comm_lost = False

        state_str = data.get("Station_Status_Str", "Unknown")
        color = STATUS_COLORS.get(state_str, "#999")
        self.state_label.setText(state_str)
        self.state_label.setStyleSheet(f"color: {color}")

        mode = data.get("Operating_Mode")
        self.mode_label.setText("Developer" if mode else "Production")

        carrier = data.get("Carrier_Present")
        self.carrier_label.setText("Present" if carrier else "Empty")

        s1 = data.get("Sensor1_mm")
        s2 = data.get("Sensor2_mm")
        diff = data.get("Differential_mm")
        pf = data.get("Pass_Fail")

        if s1 is not None:
            self.sensor1_label.setText(f"{s1:.2f} mm")
        if s2 is not None:
            self.sensor2_label.setText(f"{s2:.2f} mm")
        if diff is not None:
            self.diff_label.setText(f"{diff:.2f} mm")
        if pf is not None:
            result_text = "PASS" if pf else "FAIL"
            result_color = "#4CAF50" if pf else "#F44336"
            self.result_label.setText(result_text)
            self.result_label.setStyleSheet(f"color: {result_color}")

        pc = data.get("Pass_Count", 0) or 0
        fc = data.get("Fail_Count", 0) or 0
        self.pass_count_label.setText(f"Pass: {pc}")
        self.fail_count_label.setText(f"Fail: {fc}")

        measurement_done = data.get("Measurement_Done", False)

        # Acknowledge on the rising edge of Measurement_Done, not on the return to Idle. In
        # automatic mode the PLC only goes idle after the acknowledgement, so waiting for Idle
        # first leaves both sides waiting for each other.
        if measurement_done and not self._last_measurement_done and self.order_mgr.current_wo_id is not None:
            s1_now = data.get("Sensor1_mm") or 0.0
            s2_now = data.get("Sensor2_mm") or 0.0
            diff_now = data.get("Differential_mm") or 0.0
            tol = self.order_mgr.tolerances
            mes_pass = tol['lower_limit'] <= diff_now <= tol['upper_limit']
            wo_id = self.order_mgr.on_measurement_complete(s1_now, s2_now, diff_now, mes_pass)
            if wo_id:
                oee_data = self.quality.compute_oee(wo_id)
                self._update_oee_display(oee_data)
                self._refresh_spc()
                self._refresh_order_table()

        self._last_measurement_done = measurement_done

        self.order_mgr.try_dispatch()

        oee = self.quality.get_latest_oee()
        self._update_oee_display(oee)

    def _update_oee_display(self, oee):
        self.avail_label.setText(f"{oee['availability']:.1%}")
        self.perf_label.setText(f"{oee['performance']:.1%}")
        self.qual_label.setText(f"{oee['quality']:.1%}")
        self.oee_label.setText(f"{oee['oee']:.1%}")

    def _refresh_order_table(self):
        status = self.status_filter.currentText() if hasattr(self, 'status_filter') else 'All'
        orders = self.db.get_all_work_orders(status_filter=status)

        self.order_table.setRowCount(len(orders))
        for i, wo in enumerate(orders):
            self.order_table.setItem(i, 0, QTableWidgetItem(str(wo['wo_id'])))
            self.order_table.setItem(i, 1, QTableWidgetItem(str(wo['order_id'])))
            self.order_table.setItem(i, 2, QTableWidgetItem(str(wo['part_number'])))
            self.order_table.setItem(i, 3, QTableWidgetItem(wo['priority']))
            self.order_table.setItem(i, 4, QTableWidgetItem(wo['status']))
            self.order_table.setItem(i, 5, QTableWidgetItem((wo['start_time'] or '—')[:19].replace('T', ' ')[-8:]))
            ct = wo['cycle_time_s']
            self.order_table.setItem(i, 6, QTableWidgetItem(f"{ct:.1f}s" if ct else '—'))

            color = WO_STATUS_COLORS.get(wo['status'], QColor(255, 255, 255))
            for j in range(7):
                self.order_table.item(i, j).setBackground(color)

    def _refresh_spc(self):
        spc_data = self.quality.get_spc_data(n=20)
        self.spc_canvas.update_chart(spc_data)
