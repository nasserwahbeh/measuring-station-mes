"""
QualityAnalytics Module
Computes OEE (Availability, Performance, Quality).
Generates SPC X-bar control chart data.
"""
import math
from datetime import datetime

from .database_manager import DatabaseManager

# Expected time for one measurement cycle.
IDEAL_CYCLE_TIME_S = 10.0


class QualityAnalytics:
    """
    Computes OEE and SPC data from the database.
    Called after each completed work order.
    """

    def __init__(self, db: DatabaseManager):
        self.db = db

    # ── OEE ──

    def compute_oee(self, wo_id):
        """
        Compute OEE and log it. Call after each completed work order.
        Returns dict with availability, performance, quality, oee.
        """
        availability = self.compute_availability()
        performance = self.compute_performance()
        quality = self.compute_quality()
        oee = availability * performance * quality

        self.db.insert_oee_log(wo_id, availability, performance, quality, oee)

        result = {
            "availability": round(availability, 4),
            "performance": round(performance, 4),
            "quality": round(quality, 4),
            "oee": round(oee, 4),
        }
        print(f"[QualityAnalytics] OEE: A={result['availability']:.1%} "
              f"P={result['performance']:.1%} Q={result['quality']:.1%} "
              f"OEE={result['oee']:.1%}")
        return result

    def compute_availability(self):
        """
        Availability = time spent on work orders / time since the first one started.
        Idle time counts against it, whether or not the station was at fault.
        """
        cursor = self.db.conn.cursor()
        cursor.execute("""
            SELECT
                MIN(start_time) as first_start,
                SUM(cycle_time_s) as total_run
            FROM work_orders
            WHERE status IN ('Complete', 'Failed') AND start_time IS NOT NULL
        """)
        row = cursor.fetchone()

        if not row or not row['first_start'] or not row['total_run']:
            return 1.0  # no data yet

        first = datetime.fromisoformat(row['first_start'])
        elapsed = (datetime.now() - first).total_seconds()

        if elapsed <= 0:
            return 1.0

        return min(row['total_run'] / elapsed, 1.0)

    def compute_performance(self):
        """
        Performance = (Ideal Cycle Time × Total Parts Processed) / Total Run Time
        """
        cursor = self.db.conn.cursor()
        cursor.execute("""
            SELECT
                COUNT(*) as total_parts,
                SUM(cycle_time_s) as total_run
            FROM work_orders
            WHERE status IN ('Complete', 'Failed') AND cycle_time_s IS NOT NULL
        """)
        row = cursor.fetchone()

        if not row or row['total_parts'] == 0 or not row['total_run'] or row['total_run'] == 0:
            return 1.0

        ideal_total = IDEAL_CYCLE_TIME_S * row['total_parts']
        return min(ideal_total / row['total_run'], 1.0)

    def compute_quality(self):
        """Quality = Parts Passed QC / Total Parts Processed"""
        stats = self.db.get_measurement_stats()
        if not stats or stats['total'] == 0:
            return 1.0
        return stats['passed'] / stats['total']

    def get_latest_oee(self):
        """Get most recent OEE values from the log."""
        row = self.db.get_latest_oee()
        if row:
            return {
                "availability": row['availability'],
                "performance": row['performance'],
                "quality": row['quality'],
                "oee": row['oee'],
            }
        return {"availability": 0, "performance": 0, "quality": 0, "oee": 0}

    # ── SPC ──

    def get_spc_data(self, n=20):
        """
        Get SPC X-bar control chart data for the last n measurements.
        Returns dict with:
            values: list of differential_mm readings
            mean: running mean
            ucl: upper control limit (mean + 3*sigma)
            lcl: lower control limit (mean - 3*sigma)
            out_of_control: list of indices where value is outside UCL/LCL
        """
        measurements = self.db.get_recent_measurements(limit=n)

        if not measurements:
            return {"values": [], "mean": 0, "ucl": 0, "lcl": 0, "out_of_control": []}

        # Reverse so oldest first (DB returns newest first)
        values = [m['differential_mm'] for m in reversed(measurements)]

        if len(values) < 2:
            mean = values[0] if values else 0
            return {"values": values, "mean": mean, "ucl": mean, "lcl": mean, "out_of_control": []}

        mean = sum(values) / len(values)
        variance = sum((v - mean) ** 2 for v in values) / (len(values) - 1)
        sigma = math.sqrt(variance) if variance > 0 else 0

        ucl = mean + 3 * sigma
        lcl = max(mean - 3 * sigma, 0)  # can't be negative for a distance measurement

        out_of_control = [i for i, v in enumerate(values) if v > ucl or v < lcl]

        return {
            "values": values,
            "mean": round(mean, 3),
            "ucl": round(ucl, 3),
            "lcl": round(lcl, 3),
            "out_of_control": out_of_control,
        }
