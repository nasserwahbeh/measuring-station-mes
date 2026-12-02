"""Background loop that follows the station, stores results and starts the next order."""
import logging
import threading

from .database_manager import DatabaseManager
from .opcua_client import IDLE, OPCUAClient, StationError, StationReading
from .order_manager import OrderManager
from .quality_analytics import QualityAnalytics

logger = logging.getLogger(__name__)


class StationMonitor:
    """
    Owns the PLC connection and talks to it from its own thread, so a slow or lost
    connection never blocks the dashboard. Reconnects by itself.
    """

    def __init__(
        self,
        client: OPCUAClient,
        db: DatabaseManager,
        orders: OrderManager,
        quality: QualityAnalytics,
        poll_seconds: float = 0.5,
        reconnect_seconds: float = 5.0,
    ) -> None:
        self._client = client
        self._db = db
        self._orders = orders
        self._quality = quality
        self._poll_seconds = poll_seconds
        self._reconnect_seconds = reconnect_seconds
        self._latest: StationReading | None = None
        self._is_connection_lost = False
        self._was_measurement_done = False
        self._has_left_idle = False
        self._had_error = False
        self._stopping = threading.Event()
        self._thread = threading.Thread(target=self._follow, name="station-monitor", daemon=True)

    @property
    def latest(self) -> StationReading | None:
        """The last reading, or None while there is no connection."""
        return self._latest

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stopping.set()

        if self._thread.is_alive():
            self._thread.join(timeout=15)

        self._client.disconnect()

    def _follow(self) -> None:
        while not self._stopping.is_set():
            try:
                if not self._client.connected:
                    self._client.connect()

                self.poll()
                self._is_connection_lost = False
                self._stopping.wait(self._poll_seconds)
            except StationError as error:
                self._handle_lost_connection(error)
            except Exception:
                # The loop must outlive a bug in one cycle, or the station would stop unnoticed.
                logger.exception("Unexpected error while following the station")
                self._stopping.wait(self._reconnect_seconds)

    def poll(self) -> None:
        """Read the station once and react to what changed."""
        reading = self._client.read_station()
        self._latest = reading

        if reading.has_error and not self._had_error:
            self._db.log_alarm(f"PLC_{reading.error_code}", "The station reported a fault", "Critical")

        self._had_error = reading.has_error

        # Acknowledge on the rising edge of Measurement_Done, not on the return to idle. In
        # automatic mode the PLC only goes idle after the acknowledgement, so waiting for idle
        # first leaves both sides waiting for each other.
        if reading.is_measurement_done and not self._was_measurement_done:
            self._store_result(reading)

        self._was_measurement_done = reading.is_measurement_done

        if reading.state != IDLE:
            self._has_left_idle = True
            return

        # Back to idle without a result, for example after an emergency stop.
        if self._has_left_idle:
            self._orders.requeue_active()
            self._has_left_idle = False

        self._orders.dispatch_next()

    def _store_result(self, reading: StationReading) -> None:
        wo_id = self._orders.record_result(reading.sensor1_mm, reading.sensor2_mm, reading.differential_mm)

        if wo_id is not None:
            self._quality.log_oee(wo_id)

        # Also when the work order was cancelled, or the PLC would hold the carrier.
        self._client.send_mes_ack()

    def _handle_lost_connection(self, error: StationError) -> None:
        if not self._is_connection_lost:
            logger.warning("%s. Retrying every %s s", error, self._reconnect_seconds)
            self._db.log_alarm("CONNECTION_LOST", str(error), "Critical")

        self._is_connection_lost = True
        self._latest = None
        # A result waiting when the connection returns still has to be stored and acknowledged.
        self._was_measurement_done = False
        self._has_left_idle = True
        self._client.disconnect()
        self._stopping.wait(self._reconnect_seconds)
