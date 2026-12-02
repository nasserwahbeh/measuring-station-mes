"""
DatabaseManager Module
Provides all SQLite database operations for the MES.
Owns the schema and every write.
"""
import sqlite3
from datetime import datetime


class DatabaseManager:
    def __init__(self, db_path="mes_database.db"):
        self.db_path = db_path
        self.conn = sqlite3.connect(db_path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA foreign_keys=ON")
        self._create_tables()

    def _create_tables(self):
        cursor = self.conn.cursor()

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS production_orders (
                order_id    INTEGER PRIMARY KEY AUTOINCREMENT,
                part_number INTEGER NOT NULL,
                quantity    INTEGER NOT NULL CHECK(quantity BETWEEN 1 AND 100),
                priority    TEXT NOT NULL CHECK(priority IN ('Low','Normal','High')),
                status      TEXT NOT NULL DEFAULT 'Pending',
                created_at  TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS work_orders (
                wo_id        INTEGER PRIMARY KEY AUTOINCREMENT,
                order_id     INTEGER NOT NULL REFERENCES production_orders(order_id),
                work_plan_id INTEGER NOT NULL,
                status       TEXT NOT NULL DEFAULT 'Pending',
                start_time   TIMESTAMP,
                end_time     TIMESTAMP,
                cycle_time_s REAL
            )
        """)

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS measurement_results (
                result_id       INTEGER PRIMARY KEY AUTOINCREMENT,
                wo_id           INTEGER NOT NULL REFERENCES work_orders(wo_id),
                sensor1_mm      REAL NOT NULL,
                sensor2_mm      REAL NOT NULL,
                differential_mm REAL NOT NULL,
                upper_limit_mm  REAL NOT NULL,
                lower_limit_mm  REAL NOT NULL,
                pass_fail       TEXT NOT NULL CHECK(pass_fail IN ('Pass','Fail')),
                measured_at     TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS oee_log (
                log_id       INTEGER PRIMARY KEY AUTOINCREMENT,
                wo_id        INTEGER NOT NULL REFERENCES work_orders(wo_id),
                availability REAL NOT NULL,
                performance  REAL NOT NULL,
                quality      REAL NOT NULL,
                oee          REAL NOT NULL,
                logged_at    TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS alarm_log (
                alarm_id    INTEGER PRIMARY KEY AUTOINCREMENT,
                error_code  TEXT NOT NULL,
                description TEXT NOT NULL,
                severity    TEXT NOT NULL,
                occurred_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)

        self.conn.commit()

    # ── Production Orders ──

    def insert_production_order(self, part_number, quantity, priority):
        cursor = self.conn.cursor()
        cursor.execute(
            "INSERT INTO production_orders (part_number, quantity, priority) VALUES (?, ?, ?)",
            (part_number, quantity, priority)
        )
        self.conn.commit()
        return cursor.lastrowid

    def complete_production_order_if_finished(self, order_id):
        """Complete the order once none of its work orders is waiting or running."""
        self.conn.execute("""
            UPDATE production_orders SET status = 'Complete'
            WHERE order_id = ? AND NOT EXISTS (
                SELECT 1 FROM work_orders
                WHERE order_id = ? AND status IN ('Pending', 'In Progress')
            )
        """, (order_id, order_id))
        self.conn.commit()

    def get_production_order(self, order_id):
        cursor = self.conn.cursor()
        cursor.execute("SELECT * FROM production_orders WHERE order_id = ?", (order_id,))
        return cursor.fetchone()

    def update_production_order_status(self, order_id, status):
        self.conn.execute(
            "UPDATE production_orders SET status = ? WHERE order_id = ?",
            (status, order_id)
        )
        self.conn.commit()

    # ── Work Orders ──

    def insert_work_order(self, order_id, work_plan_id):
        cursor = self.conn.cursor()
        cursor.execute(
            "INSERT INTO work_orders (order_id, work_plan_id) VALUES (?, ?)",
            (order_id, work_plan_id)
        )
        self.conn.commit()
        return cursor.lastrowid

    def get_work_order(self, wo_id):
        cursor = self.conn.cursor()
        cursor.execute("SELECT * FROM work_orders WHERE wo_id = ?", (wo_id,))
        return cursor.fetchone()

    def get_next_scheduled_work_order(self):
        """Get next Pending work order: High > Normal > Low, FIFO within equal priority."""
        cursor = self.conn.cursor()
        cursor.execute("""
            SELECT wo.*, po.priority, po.part_number
            FROM work_orders wo
            JOIN production_orders po ON wo.order_id = po.order_id
            WHERE wo.status = 'Pending'
            ORDER BY
                CASE po.priority
                    WHEN 'High'   THEN 1
                    WHEN 'Normal' THEN 2
                    WHEN 'Low'    THEN 3
                END,
                wo.wo_id ASC
            LIMIT 1
        """)
        return cursor.fetchone()

    def update_work_order_status(self, wo_id, status):
        now = datetime.now().isoformat()
        if status == 'In Progress':
            self.conn.execute(
                "UPDATE work_orders SET status = ?, start_time = ? WHERE wo_id = ?",
                (status, now, wo_id)
            )
        elif status in ('Complete', 'Failed'):
            # compute cycle time
            cursor = self.conn.cursor()
            cursor.execute("SELECT start_time FROM work_orders WHERE wo_id = ?", (wo_id,))
            row = cursor.fetchone()
            cycle_time = None
            if row and row['start_time']:
                start = datetime.fromisoformat(row['start_time'])
                cycle_time = (datetime.now() - start).total_seconds()
            self.conn.execute(
                "UPDATE work_orders SET status = ?, end_time = ?, cycle_time_s = ? WHERE wo_id = ?",
                (status, now, cycle_time, wo_id)
            )
        else:
            self.conn.execute(
                "UPDATE work_orders SET status = ? WHERE wo_id = ?",
                (status, wo_id)
            )
        self.conn.commit()

    def get_all_work_orders(self, status_filter=None, part_number_filter=None):
        query = """
            SELECT wo.*, po.priority, po.part_number
            FROM work_orders wo
            JOIN production_orders po ON wo.order_id = po.order_id
            WHERE 1=1
        """
        params = []
        if status_filter and status_filter != 'All':
            query += " AND wo.status = ?"
            params.append(status_filter)
        if part_number_filter:
            query += " AND po.part_number = ?"
            params.append(part_number_filter)
        query += " ORDER BY wo.wo_id DESC"
        cursor = self.conn.cursor()
        cursor.execute(query, params)
        return cursor.fetchall()

    def cancel_work_order(self, wo_id):
        self.conn.execute(
            "UPDATE work_orders SET status = 'Cancelled' WHERE wo_id = ? "
            "AND status IN ('Pending', 'In Progress')",
            (wo_id,)
        )
        self.conn.commit()

    # ── Measurement Results ──

    def insert_measurement_result(self, wo_id, sensor1, sensor2, differential,
                                   upper_limit, lower_limit, pass_fail):
        cursor = self.conn.cursor()
        cursor.execute("""
            INSERT INTO measurement_results
                (wo_id, sensor1_mm, sensor2_mm, differential_mm,
                 upper_limit_mm, lower_limit_mm, pass_fail)
            VALUES (?, ?, ?, ?, ?, ?, ?)
        """, (wo_id, sensor1, sensor2, differential, upper_limit, lower_limit, pass_fail))
        self.conn.commit()
        return cursor.lastrowid

    def get_recent_measurements(self, limit=20):
        cursor = self.conn.cursor()
        cursor.execute("""
            SELECT * FROM measurement_results
            ORDER BY result_id DESC LIMIT ?
        """, (limit,))
        return cursor.fetchall()

    def get_measurement_stats(self):
        """Return total pass/fail counts."""
        cursor = self.conn.cursor()
        cursor.execute("""
            SELECT
                COUNT(*) as total,
                SUM(CASE WHEN pass_fail='Pass' THEN 1 ELSE 0 END) as passed,
                SUM(CASE WHEN pass_fail='Fail' THEN 1 ELSE 0 END) as failed
            FROM measurement_results
        """)
        return cursor.fetchone()

    # ── OEE Log ──

    def insert_oee_log(self, wo_id, availability, performance, quality, oee):
        self.conn.execute("""
            INSERT INTO oee_log (wo_id, availability, performance, quality, oee)
            VALUES (?, ?, ?, ?, ?)
        """, (wo_id, availability, performance, quality, oee))
        self.conn.commit()

    def get_latest_oee(self):
        cursor = self.conn.cursor()
        cursor.execute("SELECT * FROM oee_log ORDER BY log_id DESC LIMIT 1")
        return cursor.fetchone()

    # ── Alarm Log ──

    def insert_alarm(self, error_code, description, severity):
        self.conn.execute("""
            INSERT INTO alarm_log (error_code, description, severity)
            VALUES (?, ?, ?)
        """, (error_code, description, severity))
        self.conn.commit()

    def get_recent_alarms(self, limit=50):
        cursor = self.conn.cursor()
        cursor.execute("""
            SELECT * FROM alarm_log ORDER BY alarm_id DESC LIMIT ?
        """, (limit,))
        return cursor.fetchall()

    def clear_history(self):
        for table in ("measurement_results", "oee_log", "alarm_log", "work_orders",
                      "production_orders"):
            self.conn.execute(f"DELETE FROM {table}")
        self.conn.commit()

    def close(self):
        self.conn.close()
