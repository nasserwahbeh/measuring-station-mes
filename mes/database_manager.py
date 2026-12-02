"""SQLite storage. Owns the schema and every query."""
import sqlite3
import threading
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

SCHEMA = """
CREATE TABLE IF NOT EXISTS production_orders (
    order_id    INTEGER PRIMARY KEY AUTOINCREMENT,
    part_number INTEGER NOT NULL,
    quantity    INTEGER NOT NULL CHECK (quantity BETWEEN 1 AND 100),
    priority    TEXT NOT NULL CHECK (priority IN ('Low', 'Normal', 'High')),
    status      TEXT NOT NULL DEFAULT 'Pending',
    created_at  TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS work_orders (
    wo_id        INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id     INTEGER NOT NULL REFERENCES production_orders (order_id),
    work_plan_id INTEGER NOT NULL,
    status       TEXT NOT NULL DEFAULT 'Pending',
    start_time   TEXT,
    end_time     TEXT,
    cycle_time_s REAL
);
CREATE INDEX IF NOT EXISTS work_orders_by_status ON work_orders (status);
CREATE TABLE IF NOT EXISTS measurement_results (
    result_id       INTEGER PRIMARY KEY AUTOINCREMENT,
    wo_id           INTEGER NOT NULL REFERENCES work_orders (wo_id),
    sensor1_mm      REAL NOT NULL,
    sensor2_mm      REAL NOT NULL,
    differential_mm REAL NOT NULL,
    upper_limit_mm  REAL NOT NULL,
    lower_limit_mm  REAL NOT NULL,
    pass_fail       TEXT NOT NULL CHECK (pass_fail IN ('Pass', 'Fail')),
    measured_at     TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS oee_log (
    log_id       INTEGER PRIMARY KEY AUTOINCREMENT,
    wo_id        INTEGER NOT NULL REFERENCES work_orders (wo_id),
    availability REAL NOT NULL,
    performance  REAL NOT NULL,
    quality      REAL NOT NULL,
    oee          REAL NOT NULL,
    logged_at    TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS alarm_log (
    alarm_id    INTEGER PRIMARY KEY AUTOINCREMENT,
    error_code  TEXT NOT NULL,
    description TEXT NOT NULL,
    severity    TEXT NOT NULL,
    occurred_at TEXT NOT NULL
);
"""


@dataclass(frozen=True)
class Measurement:
    sensor1_mm: float
    sensor2_mm: float
    differential_mm: float
    upper_limit_mm: float
    lower_limit_mm: float

    @property
    def is_pass(self) -> bool:
        return self.lower_limit_mm <= self.differential_mm <= self.upper_limit_mm


@dataclass(frozen=True)
class RunTotals:
    """What the station has done since the first finished work order started."""

    part_count: int
    passed_count: int
    run_seconds: float
    elapsed_seconds: float


def get_now() -> str:
    return datetime.now(UTC).isoformat()


class DatabaseManager:
    """
    Shared by the dashboard and the station monitor, which run in different threads.
    Each method holds the lock and is one transaction.
    """

    def __init__(self, path: str) -> None:
        self._lock = threading.RLock()
        self._connection = sqlite3.connect(path, check_same_thread=False)
        self._connection.row_factory = sqlite3.Row
        self._connection.execute("PRAGMA journal_mode = WAL")
        self._connection.execute("PRAGMA foreign_keys = ON")
        self._connection.executescript(SCHEMA)

    def close(self) -> None:
        with self._lock:
            self._connection.close()

    def _query(self, sql: str, parameters: tuple[Any, ...] = ()) -> list[sqlite3.Row]:
        with self._lock:
            return self._connection.execute(sql, parameters).fetchall()

    # Orders

    def create_order(self, part_number: int, quantity: int, priority: str, work_plan_id: int) -> int:
        """Store a production order with one work order per unit."""
        with self._lock, self._connection:
            order_id = self._connection.execute(
                "INSERT INTO production_orders (part_number, quantity, priority, created_at) VALUES (?, ?, ?, ?)",
                (part_number, quantity, priority, get_now()),
            ).lastrowid
            self._connection.executemany(
                "INSERT INTO work_orders (order_id, work_plan_id) VALUES (?, ?)",
                [(order_id, work_plan_id)] * quantity,
            )

        assert order_id is not None
        return order_id

    def get_order_status(self, order_id: int) -> str:
        return self._query("SELECT status FROM production_orders WHERE order_id = ?", (order_id,))[0]["status"]

    def get_next_work_order(self) -> int | None:
        """The waiting work order with the highest priority, oldest first."""
        rows = self._query("""
            SELECT wo_id FROM work_orders JOIN production_orders USING (order_id)
            WHERE work_orders.status = 'Pending'
            ORDER BY CASE priority WHEN 'High' THEN 1 WHEN 'Normal' THEN 2 ELSE 3 END, wo_id
            LIMIT 1
        """)
        return rows[0]["wo_id"] if rows else None

    def list_work_orders(self, status: str | None = None, limit: int = 200) -> list[sqlite3.Row]:
        """Newest first."""
        return self._query("""
            SELECT wo_id, order_id, part_number, priority, work_orders.status, start_time, cycle_time_s
            FROM work_orders JOIN production_orders USING (order_id)
            WHERE ? IS NULL OR work_orders.status = ?
            ORDER BY wo_id DESC LIMIT ?
        """, (status, status, limit))

    def start_work_order(self, wo_id: int) -> None:
        with self._lock, self._connection:
            self._connection.execute(
                "UPDATE work_orders SET status = 'In Progress', start_time = ? WHERE wo_id = ?", (get_now(), wo_id))
            self._connection.execute("""
                UPDATE production_orders SET status = 'In Progress'
                WHERE order_id = (SELECT order_id FROM work_orders WHERE wo_id = ?)
            """, (wo_id,))

    def finish_work_order(self, wo_id: int, measurement: Measurement) -> None:
        """Store the result and close the work order."""
        with self._lock, self._connection:
            started_at = self._connection.execute(
                "SELECT start_time FROM work_orders WHERE wo_id = ?", (wo_id,)).fetchone()["start_time"]
            now = get_now()
            cycle_seconds = (datetime.fromisoformat(now) - datetime.fromisoformat(started_at)).total_seconds()
            self._connection.execute("""
                INSERT INTO measurement_results (wo_id, sensor1_mm, sensor2_mm, differential_mm,
                                                 upper_limit_mm, lower_limit_mm, pass_fail, measured_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """, (wo_id, measurement.sensor1_mm, measurement.sensor2_mm, measurement.differential_mm,
                  measurement.upper_limit_mm, measurement.lower_limit_mm,
                  "Pass" if measurement.is_pass else "Fail", now))
            self._connection.execute(
                "UPDATE work_orders SET status = ?, end_time = ?, cycle_time_s = ? WHERE wo_id = ?",
                ("Complete" if measurement.is_pass else "Failed", now, cycle_seconds, wo_id))
            self._close_finished_orders()

    def cancel_work_order(self, wo_id: int) -> bool:
        """Cancel a waiting or running work order. Returns False when it was already closed."""
        with self._lock, self._connection:
            cursor = self._connection.execute("""
                UPDATE work_orders SET status = 'Cancelled', end_time = ?
                WHERE wo_id = ? AND status IN ('Pending', 'In Progress')
            """, (get_now(), wo_id))
            self._close_finished_orders()

            return cursor.rowcount == 1

    def requeue_interrupted_work_orders(self) -> int:
        """Put back what was running when the application last closed, to be measured again."""
        with self._lock, self._connection:
            return self._connection.execute(
                "UPDATE work_orders SET status = 'Pending', start_time = NULL WHERE status = 'In Progress'").rowcount

    def _close_finished_orders(self) -> None:
        self._connection.execute("""
            UPDATE production_orders SET status = 'Complete'
            WHERE status != 'Complete' AND NOT EXISTS (
                SELECT 1 FROM work_orders
                WHERE work_orders.order_id = production_orders.order_id AND status IN ('Pending', 'In Progress')
            )
        """)

    # Quality

    def list_recent_differentials(self, limit: int) -> list[float]:
        """Oldest first."""
        rows = self._query(
            "SELECT differential_mm FROM measurement_results ORDER BY result_id DESC LIMIT ?", (limit,))
        return [row["differential_mm"] for row in reversed(rows)]

    def get_run_totals(self) -> RunTotals | None:
        """None until a work order has finished."""
        row = self._query("""
            SELECT COUNT(*) AS part_count, SUM(pass_fail = 'Pass') AS passed_count,
                   SUM(cycle_time_s) AS run_seconds, MIN(start_time) AS first_start
            FROM measurement_results JOIN work_orders USING (wo_id)
        """)[0]

        if row["part_count"] == 0:
            return None

        elapsed = datetime.now(UTC) - datetime.fromisoformat(row["first_start"])
        return RunTotals(row["part_count"], row["passed_count"], row["run_seconds"], elapsed.total_seconds())

    def log_oee(self, wo_id: int, availability: float, performance: float, quality: float, oee: float) -> None:
        with self._lock, self._connection:
            self._connection.execute("""
                INSERT INTO oee_log (wo_id, availability, performance, quality, oee, logged_at)
                VALUES (?, ?, ?, ?, ?, ?)
            """, (wo_id, availability, performance, quality, oee, get_now()))

    def get_latest_oee(self) -> sqlite3.Row | None:
        rows = self._query("SELECT * FROM oee_log ORDER BY log_id DESC LIMIT 1")
        return rows[0] if rows else None

    # Alarms

    def log_alarm(self, error_code: str, description: str, severity: str) -> None:
        with self._lock, self._connection:
            self._connection.execute(
                "INSERT INTO alarm_log (error_code, description, severity, occurred_at) VALUES (?, ?, ?, ?)",
                (error_code, description, severity, get_now()))

    def list_alarms(self, limit: int = 50) -> list[sqlite3.Row]:
        """Newest first."""
        return self._query("SELECT * FROM alarm_log ORDER BY alarm_id DESC LIMIT ?", (limit,))

    def clear_history(self) -> None:
        with self._lock, self._connection:
            for table in ("measurement_results", "oee_log", "alarm_log", "work_orders", "production_orders"):
                self._connection.execute(f"DELETE FROM {table}")
