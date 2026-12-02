"""Overall equipment effectiveness (OEE) and statistical process control (SPC)."""
import statistics
from dataclasses import dataclass

from .database_manager import DatabaseManager

# Expected time for one measurement cycle.
IDEAL_CYCLE_SECONDS = 10.0
CONTROL_LIMIT_SIGMAS = 3


@dataclass(frozen=True)
class Oee:
    availability: float
    """Time spent on work orders, as a share of the time since the first one started."""
    performance: float
    """Ideal cycle time as a share of the actual one."""
    quality: float
    """Share of parts within tolerance."""

    @property
    def overall(self) -> float:
        return self.availability * self.performance * self.quality


@dataclass(frozen=True)
class ControlChart:
    values: list[float]
    mean: float
    upper_limit: float
    lower_limit: float

    @property
    def outliers(self) -> list[int]:
        """Positions of the values outside the control limits."""
        return [
            index for index, value in enumerate(self.values)
            if not self.lower_limit <= value <= self.upper_limit
        ]


class QualityAnalytics:
    def __init__(self, db: DatabaseManager) -> None:
        self._db = db

    def log_oee(self, wo_id: int) -> Oee | None:
        """Compute OEE over the whole history and store it against the work order that just finished."""
        totals = self._db.get_run_totals()

        if totals is None:
            return None

        oee = Oee(
            availability=min(totals.run_seconds / max(totals.elapsed_seconds, 1e-9), 1.0),
            performance=min(IDEAL_CYCLE_SECONDS * totals.part_count / max(totals.run_seconds, 1e-9), 1.0),
            quality=totals.passed_count / totals.part_count,
        )
        self._db.log_oee(wo_id, oee.availability, oee.performance, oee.quality, oee.overall)
        return oee

    def get_latest_oee(self) -> Oee | None:
        row = self._db.get_latest_oee()
        return Oee(row["availability"], row["performance"], row["quality"]) if row else None

    def get_control_chart(self, size: int = 20) -> ControlChart | None:
        """Control chart of the latest measurements. None until there is one."""
        values = self._db.list_recent_differentials(size)

        if not values:
            return None

        mean = statistics.fmean(values)
        margin = CONTROL_LIMIT_SIGMAS * statistics.stdev(values) if len(values) > 1 else 0.0
        return ControlChart(values, mean, upper_limit=mean + margin, lower_limit=max(mean - margin, 0.0))
