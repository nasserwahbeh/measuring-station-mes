"""
Simulated PLC.

An OPC UA server with the same nodes as the station's OPCUA_data block. It steps
through the same states, produces slightly random measurements, and follows the
same start and acknowledge handshakes, so the MES runs without the hardware.
"""
import logging
import random
import threading
import time
from typing import Any

from opcua import Server, ua

from .opcua_client import DATA_BLOCK, IDLE, NAMESPACE_INDEX, WRITE_NODES, node_identifier

logger = logging.getLogger(__name__)

# Shorter than the pulses of the MES, so no rising edge is missed.
SCAN_SECONDS = 0.02
ACK_TIMEOUT_SECONDS = 5.0

CARRIER_INCOMING, RFID_READING, MEASURING, EVALUATING, RFID_WRITING, RELEASING = range(1, 7)
STATE_SECONDS = {
    CARRIER_INCOMING: 2.0,
    RFID_READING: 1.0,
    MEASURING: 2.0,
    EVALUATING: 1.0,
    RFID_WRITING: 1.0,
    RELEASING: 2.0,
}

VARIABLES: dict[str, tuple[Any, ua.VariantType]] = {
    "Station_Status": (IDLE, ua.VariantType.Int16),
    "Operating_Mode": (True, ua.VariantType.Boolean),
    "Carrier_Present": (False, ua.VariantType.Boolean),
    "Sensor1_mm": (0.0, ua.VariantType.Float),
    "Sensor2_mm": (0.0, ua.VariantType.Float),
    "Differential_mm": (0.0, ua.VariantType.Float),
    "Pass_Fail": (False, ua.VariantType.Boolean),
    "Measurement_Done": (False, ua.VariantType.Boolean),
    "Error_Code": (0, ua.VariantType.Int16),
    "Error_Active": (False, ua.VariantType.Boolean),
    "Pass_Count": (0, ua.VariantType.Int32),
    "Fail_Count": (0, ua.VariantType.Int32),
    "Order_ID": (0, ua.VariantType.Int32),
    "Upper_Limit": (1.5, ua.VariantType.Float),
    "Lower_Limit": (0.5, ua.VariantType.Float),
    "Default_Diff": (1.0, ua.VariantType.Float),
    "Start_Order": (False, ua.VariantType.Boolean),
    "MES_Ack": (False, ua.VariantType.Boolean),
}


class MockPLC:
    """`speed` divides the duration of every state. `seed` makes the measurements repeatable."""

    def __init__(self, port: int = 12345, speed: float = 1.0, seed: int | None = None) -> None:
        self.endpoint = f"opc.tcp://127.0.0.1:{port}"
        self.missed_ack_count = 0
        self._speed = speed
        self._random = random.Random(seed)
        self._nodes: dict[str, Any] = {}
        self._stopping = threading.Event()
        self._thread = threading.Thread(target=self._scan, name="mock-plc", daemon=True)
        self._server = Server()
        self._server.set_endpoint(self.endpoint)
        self._server.set_server_name("Mock measuring station")

    def start(self) -> None:
        # Pad the namespace table so the data block lands where a real S7-1500 has it.
        index = self._server.register_namespace("urn:mock-plc")
        while index < NAMESPACE_INDEX:
            index = self._server.register_namespace(f"urn:mock-plc:{index + 1}")

        block = self._server.get_objects_node().add_object(index, DATA_BLOCK)
        for name, (value, variant_type) in VARIABLES.items():
            node = block.add_variable(ua.NodeId(node_identifier(name), index), name, value, variant_type)
            if name in WRITE_NODES:
                node.set_writable()
            self._nodes[name] = node

        self._server.start()
        self._thread.start()
        logger.info("Simulated PLC listening on %s", self.endpoint)

    def stop(self) -> None:
        self._stopping.set()
        self._thread.join(timeout=5)
        self._server.stop()

    def read(self, name: str) -> Any:
        return self._nodes[name].get_value()

    def write(self, name: str, value: Any) -> None:
        self._nodes[name].set_value(value, VARIABLES[name][1])

    def _hold(self, state: int) -> None:
        self.write("Station_Status", state)
        self._stopping.wait(STATE_SECONDS[state] / self._speed)

    def _wait_for(self, name: str, timeout: float | None = None) -> bool:
        """Wait until a bit is set. Returns False on a timeout or at shutdown."""
        started_at = time.monotonic()
        while not self._stopping.is_set():
            if self.read(name):
                return True
            if timeout is not None and time.monotonic() - started_at > timeout:
                return False
            time.sleep(SCAN_SECONDS)
        return False

    def _scan(self) -> None:
        while not self._stopping.is_set():
            self.write("Station_Status", IDLE)
            if self._wait_for("Start_Order"):
                self._process_carrier()

    def _process_carrier(self) -> None:
        self._hold(CARRIER_INCOMING)
        self.write("Carrier_Present", True)
        self._hold(RFID_READING)
        self._hold(MEASURING)
        differential = self._measure()
        self._hold(EVALUATING)
        self._evaluate(differential)
        self._hold(RFID_WRITING)
        self.write("Station_Status", RELEASING)
        self.write("Measurement_Done", True)
        self._release()

    def _measure(self) -> float:
        sensor1 = 15.0 + self._random.uniform(-0.5, 0.5)
        sensor2 = sensor1 + self.read("Default_Diff") + self._random.gauss(0, 0.25)
        differential = round(abs(sensor2 - sensor1), 2)
        self.write("Sensor1_mm", round(sensor1, 2))
        self.write("Sensor2_mm", round(sensor2, 2))
        self.write("Differential_mm", differential)
        return differential

    def _evaluate(self, differential: float) -> None:
        is_pass = self.read("Lower_Limit") <= differential <= self.read("Upper_Limit")
        counter = "Pass_Count" if is_pass else "Fail_Count"
        self.write("Pass_Fail", is_pass)
        self.write(counter, self.read(counter) + 1)

    def _release(self) -> None:
        """In automatic mode the carrier is held until the MES has stored the result."""
        if not self.read("Operating_Mode"):
            self._hold(RELEASING)
        elif not self._wait_for("MES_Ack", ACK_TIMEOUT_SECONDS) and not self._stopping.is_set():
            self.missed_ack_count += 1
            logger.warning("No acknowledgement from the MES, releasing anyway")

        self.write("Carrier_Present", False)
        self.write("Measurement_Done", False)
