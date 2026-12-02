"""OPC UA session with the PLC: reads the station, starts orders, acknowledges results."""
import logging
import time
from concurrent.futures import CancelledError
from dataclasses import dataclass
from typing import Any

from opcua import Client, ua

logger = logging.getLogger(__name__)

# S7-1500 CPUs expose user data blocks in this namespace.
NAMESPACE_INDEX = 3
DATA_BLOCK = "OPCUA_data"
TIMEOUT_SECONDS = 5
PULSE_SECONDS = 0.1

IDLE = 0
STATION_STATES = {
    IDLE: "Idle",
    1: "Carrier incoming",
    2: "RFID reading",
    3: "Measuring",
    4: "Evaluating",
    5: "RFID writing",
    6: "Releasing",
    7: "Error",
    8: "Emergency stop",
}

# In the order of the fields of StationReading.
READ_NODES = (
    "Station_Status", "Operating_Mode", "Carrier_Present",
    "Sensor1_mm", "Sensor2_mm", "Differential_mm",
    "Pass_Fail", "Measurement_Done",
    "Error_Code", "Error_Active",
    "Pass_Count", "Fail_Count",
)
WRITE_NODES = ("Order_ID", "Upper_Limit", "Lower_Limit", "Default_Diff", "Start_Order", "MES_Ack")

CONNECTION_ERRORS = (ua.UaError, OSError, TimeoutError, CancelledError)


class StationError(Exception):
    """The PLC could not be reached, or refused a request."""


@dataclass(frozen=True)
class StationReading:
    """Everything the PLC reports, read in one request."""

    state: int
    is_automatic: bool
    has_carrier: bool
    sensor1_mm: float
    sensor2_mm: float
    differential_mm: float
    is_pass: bool
    is_measurement_done: bool
    error_code: int
    has_error: bool
    pass_count: int
    fail_count: int

    @property
    def state_name(self) -> str:
        return STATION_STATES.get(self.state, f"Unknown ({self.state})")


def node_identifier(name: str) -> str:
    """String identifier of a variable, quoted the way TIA Portal exports it."""
    return f'"{DATA_BLOCK}"."{name}"'


class OPCUAClient:
    """Every method raises StationError when the PLC does not answer."""

    def __init__(self, endpoint: str) -> None:
        self.endpoint = endpoint
        self.connected = False
        self._client: Client | None = None
        self._nodes: dict[str, Any] = {}

    def connect(self) -> None:
        client = Client(self.endpoint, timeout=TIMEOUT_SECONDS)
        try:
            client.connect()
        except CONNECTION_ERRORS as error:
            raise StationError(f"Could not connect to {self.endpoint}: {error!r}") from error

        self._client = client
        self._nodes = {
            name: client.get_node(f"ns={NAMESPACE_INDEX};s={node_identifier(name)}")
            for name in READ_NODES + WRITE_NODES
        }
        self.connected = True
        logger.info("Connected to %s", self.endpoint)

    def disconnect(self) -> None:
        client, self._client = self._client, None
        self.connected = False
        self._nodes = {}

        if client is None:
            return

        try:
            client.disconnect()
        except CONNECTION_ERRORS as error:
            logger.debug("The session was already closed: %r", error)

    def read_station(self) -> StationReading:
        if self._client is None:
            raise StationError("Not connected")

        try:
            values = self._client.get_values([self._nodes[name] for name in READ_NODES])
        except CONNECTION_ERRORS as error:
            raise StationError(f"Could not read the station: {error!r}") from error

        missing = [name for name, value in zip(READ_NODES, values, strict=True) if value is None]

        if missing:
            raise StationError(f"The PLC has no value for {', '.join(missing)}")

        return StationReading(*values)

    def dispatch_work_order(self, wo_id: int, upper: float, lower: float, default_diff: float) -> None:
        """Write the order parameters, then trigger execution."""
        self._write("Order_ID", wo_id, ua.VariantType.Int32)
        self._write("Upper_Limit", upper, ua.VariantType.Float)
        self._write("Lower_Limit", lower, ua.VariantType.Float)
        self._write("Default_Diff", default_diff, ua.VariantType.Float)
        self._pulse("Start_Order")

    def send_mes_ack(self) -> None:
        """Tell the PLC the result is stored, so it can release the carrier."""
        self._pulse("MES_Ack")

    def _write(self, name: str, value: Any, variant_type: ua.VariantType) -> None:
        if self._client is None:
            raise StationError("Not connected")

        try:
            self._nodes[name].set_value(ua.DataValue(ua.Variant(value, variant_type)))
        except CONNECTION_ERRORS as error:
            raise StationError(f"Could not write {name}: {error!r}") from error

    def _pulse(self, name: str) -> None:
        """Raise a bit briefly. The PLC reacts to the rising edge."""
        self._write(name, True, ua.VariantType.Boolean)
        time.sleep(PULSE_SECONDS)
        self._write(name, False, ua.VariantType.Boolean)
