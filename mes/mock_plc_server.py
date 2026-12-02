"""
Simulated PLC.

An OPC UA server with the same nodes as the station's OPCUA_data block. It steps
through the same states, produces slightly random measurements, and follows the
same start and acknowledge handshakes, so the MES runs without the hardware.
"""
import random
import threading
import time

from opcua import Server, ua

from .opcua_client import DATA_BLOCK, NAMESPACE_INDEX, WRITE_NODES, node_identifier

# Shorter than the MES pulse, so no rising edge is missed.
SCAN_SECONDS = 0.02
ACK_TIMEOUT_SECONDS = 5

STATE_SECONDS = {1: 2, 2: 1, 3: 2, 4: 1, 5: 1, 6: 2}

VARIABLES = {
    "Station_Status": (0, ua.VariantType.Int16),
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
    """`speed` divides the duration of every state. `seed` makes measurements repeatable."""

    def __init__(self, port=12345, speed=1.0, seed=None):
        self.endpoint = f"opc.tcp://127.0.0.1:{port}"
        self.speed = speed
        self.missed_acks = 0
        self._random = random.Random(seed)
        self._nodes = {}
        self._stopping = threading.Event()
        self._thread = threading.Thread(target=self._scan, daemon=True)

        self._server = Server()
        self._server.set_endpoint(self.endpoint)
        self._server.set_server_name("Mock measuring station")

    def start(self):
        # Pad the namespace table so the data block lands where a real S7-1500 has it.
        index = self._server.register_namespace("urn:mock-plc")
        while index < NAMESPACE_INDEX:
            index = self._server.register_namespace(f"urn:mock-plc:{index + 1}")

        block = self._server.get_objects_node().add_object(index, DATA_BLOCK)
        for name, (value, variant_type) in VARIABLES.items():
            node = block.add_variable(
                ua.NodeId(node_identifier(name), index), name, value, variant_type)
            if name in WRITE_NODES:
                node.set_writable()
            self._nodes[name] = node

        self._server.start()
        self._thread.start()
        print(f"[MockPLC] Listening on {self.endpoint}")

    def stop(self):
        self._stopping.set()
        self._thread.join(timeout=5)
        self._server.stop()

    def _get(self, name):
        return self._nodes[name].get_value()

    def _set(self, name, value):
        self._nodes[name].set_value(value, VARIABLES[name][1])

    def _enter(self, state):
        self._set("Station_Status", state)

    def _hold(self, state):
        self._enter(state)
        self._stopping.wait(STATE_SECONDS[state] / self.speed)

    def _wait_for(self, name, timeout=None):
        """Wait until a bit is set. Returns False on timeout or shutdown."""
        started = time.monotonic()
        while not self._stopping.is_set():
            if self._get(name):
                return True
            if timeout is not None and time.monotonic() - started > timeout:
                return False
            time.sleep(SCAN_SECONDS)
        return False

    def _scan(self):
        while not self._stopping.is_set():
            self._enter(0)
            if self._wait_for("Start_Order"):
                self._run_cycle()

    def _run_cycle(self):
        self._hold(1)
        self._set("Carrier_Present", True)
        self._hold(2)
        self._hold(3)

        sensor1 = 15.0 + self._random.uniform(-0.5, 0.5)
        sensor2 = sensor1 + self._get("Default_Diff") + self._random.gauss(0, 0.25)
        differential = round(abs(sensor2 - sensor1), 2)
        self._set("Sensor1_mm", round(sensor1, 2))
        self._set("Sensor2_mm", round(sensor2, 2))
        self._set("Differential_mm", differential)

        self._hold(4)
        is_pass = self._get("Lower_Limit") <= differential <= self._get("Upper_Limit")
        counter = "Pass_Count" if is_pass else "Fail_Count"
        self._set("Pass_Fail", is_pass)
        self._set(counter, self._get(counter) + 1)

        self._hold(5)
        self._enter(6)
        self._set("Measurement_Done", True)

        # In automatic mode the carrier is held until the MES has stored the result.
        if self._get("Operating_Mode"):
            is_acknowledged = self._wait_for("MES_Ack", ACK_TIMEOUT_SECONDS)
            if not is_acknowledged and not self._stopping.is_set():
                self.missed_acks += 1
                print("[MockPLC] No acknowledgement from the MES, releasing anyway")
        else:
            self._hold(6)

        self._set("Carrier_Present", False)
        self._set("Measurement_Done", False)
