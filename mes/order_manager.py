"""Order lifecycle: creation, scheduling, dispatch, results and cancellation."""
import logging
import threading
from dataclasses import dataclass
from typing import Protocol

from .database_manager import DatabaseManager, Measurement
from .opcua_client import StationError

logger = logging.getLogger(__name__)

PRIORITIES = ("Low", "Normal", "High")
LARGEST_QUANTITY = 100
WORK_PLAN_ID = 9007


class Station(Protocol):
    """The part of OPCUAClient that orders need."""

    def dispatch_work_order(self, wo_id: int, upper: float, lower: float, default_diff: float) -> None: ...


@dataclass(frozen=True)
class Tolerances:
    """Accepted range of the difference between the two sensors, in millimetres."""

    upper: float = 1.5
    default: float = 1.0
    lower: float = 0.5

    def __post_init__(self) -> None:
        if not self.upper > self.default > self.lower > 0:
            raise ValueError("Tolerances must satisfy upper > default > lower > 0")


class OrderManager:
    """Used by the dashboard and the station monitor, which run in different threads."""

    def __init__(self, db: DatabaseManager, station: Station) -> None:
        self._db = db
        self._station = station
        self._lock = threading.RLock()
        self._tolerances = Tolerances()
        self._active: tuple[int, Tolerances] | None = None

    @property
    def active_work_order(self) -> int | None:
        with self._lock:
            return self._active[0] if self._active else None

    def set_tolerances(self, tolerances: Tolerances) -> None:
        """Applies from the next dispatched work order."""
        with self._lock:
            self._tolerances = tolerances

        logger.info("New tolerances: %s", tolerances)

    def create_production_order(self, part_number: int, quantity: int, priority: str) -> int:
        if not 1 <= quantity <= LARGEST_QUANTITY:
            raise ValueError(f"Quantity must be between 1 and {LARGEST_QUANTITY}")

        if priority not in PRIORITIES:
            raise ValueError(f"Priority must be one of {', '.join(PRIORITIES)}")

        order_id = self._db.create_order(part_number, quantity, priority, WORK_PLAN_ID)
        logger.info("Order %s: %s x part %s, %s priority", order_id, quantity, part_number, priority)
        return order_id

    def dispatch_next(self) -> int | None:
        """Start the next work order. Call only while the station is idle."""
        with self._lock:
            if self._active:
                return None

            wo_id = self._db.get_next_work_order()

            if wo_id is None:
                return None

            tolerances = self._tolerances
            self._db.start_work_order(wo_id)
            self._active = (wo_id, tolerances)

        # Outside the lock, so a slow PLC does not hold up the dashboard.
        try:
            self._station.dispatch_work_order(wo_id, tolerances.upper, tolerances.lower, tolerances.default)
        except StationError:
            self.requeue_active()
            raise

        logger.info("Work order %s started", wo_id)
        return wo_id

    def requeue_active(self) -> None:
        """Put the running work order back in the queue, when the station stopped without a result."""
        with self._lock:
            if self._active is None:
                return

            logger.warning("Work order %s was interrupted and will be measured again", self._active[0])
            self._db.requeue_interrupted_work_orders()
            self._active = None

    def record_result(self, sensor1_mm: float, sensor2_mm: float, differential_mm: float) -> int | None:
        """Close the running work order. Returns None when none is running, for example after a cancellation."""
        with self._lock:
            if self._active is None:
                return None

            wo_id, tolerances = self._active
            measurement = Measurement(sensor1_mm, sensor2_mm, differential_mm, tolerances.upper, tolerances.lower)
            self._db.finish_work_order(wo_id, measurement)
            self._active = None

        logger.info("Work order %s: %.2f mm, %s", wo_id, differential_mm, "pass" if measurement.is_pass else "fail")
        return wo_id

    def cancel_work_order(self, wo_id: int) -> bool:
        """Returns False when the work order was already closed. The station finishes a cycle it has started."""
        with self._lock:
            is_cancelled = self._db.cancel_work_order(wo_id)

            if is_cancelled and self.active_work_order == wo_id:
                self._active = None

        return is_cancelled

    def clear_history(self) -> None:
        with self._lock:
            self._db.clear_history()
            self._active = None
