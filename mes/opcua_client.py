"""
OPCUAClient module.

Owns the OPC UA session with the PLC: reads station status and measurements,
writes order parameters, and drives the start and acknowledge handshakes.
"""
import time

from opcua import Client, ua

# S7-1500 CPUs expose user data blocks in this namespace.
NAMESPACE_INDEX = 3
DATA_BLOCK = "OPCUA_data"
TIMEOUT_SECONDS = 5
PULSE_SECONDS = 0.1

READ_NODES = [
    "Station_Status", "Operating_Mode", "Carrier_Present",
    "Sensor1_mm", "Sensor2_mm", "Differential_mm",
    "Pass_Fail", "Measurement_Done",
    "Error_Code", "Error_Active",
    "Pass_Count", "Fail_Count",
]

WRITE_NODES = [
    "Order_ID", "Upper_Limit", "Lower_Limit", "Default_Diff",
    "Start_Order", "MES_Ack",
]

STATION_STATES = {
    0: "Idle",
    1: "Carrier_Incoming",
    2: "RFID_Reading",
    3: "Measuring",
    4: "Evaluating",
    5: "RFID_Writing",
    6: "Releasing",
    7: "Error",
    8: "E_Stop",
}


def node_identifier(name):
    """String identifier of a variable, quoted the way TIA Portal exports it."""
    return f'"{DATA_BLOCK}"."{name}"'


class OPCUAClient:
    def __init__(self, endpoint):
        self.endpoint = endpoint
        self.client = Client(endpoint, timeout=TIMEOUT_SECONDS)
        self.nodes = {}
        self.connected = False

    def connect(self):
        """Open the session and look up every node the MES uses."""
        self.client.connect()
        self.nodes = {
            name: self.client.get_node(f"ns={NAMESPACE_INDEX};s={node_identifier(name)}")
            for name in READ_NODES + WRITE_NODES
        }
        self.connected = True
        print(f"[OPCUAClient] Connected to {self.endpoint}")

    def disconnect(self):
        try:
            self.client.disconnect()
        except Exception as e:
            print(f"[OPCUAClient] Disconnect error: {e}")
        finally:
            self.connected = False

    # ── Reading ──

    def read_node(self, name):
        """Read one value. Returns None when the read fails."""
        if name not in self.nodes:
            return None
        try:
            return self.nodes[name].get_value()
        except Exception as e:
            print(f"[OPCUAClient] Read error on '{name}': {e}")
            return None

    def read_all(self):
        """
        Read every status and measurement value.
        Raises ConnectionError when the station state cannot be read.
        """
        status = self.read_node("Station_Status")
        if status is None:
            raise ConnectionError("Station status could not be read")

        data = {name: self.read_node(name) for name in READ_NODES if name != "Station_Status"}
        data["Station_Status"] = status
        data["Station_Status_Str"] = STATION_STATES.get(status, f"Unknown({status})")
        return data

    def is_station_idle(self):
        return self.read_node("Station_Status") == 0

    # ── Writing ──

    def write_node(self, name, value, variant_type):
        if name not in self.nodes:
            return False
        try:
            self.nodes[name].set_value(ua.DataValue(ua.Variant(value, variant_type)))
            return True
        except Exception as e:
            print(f"[OPCUAClient] Write error on '{name}': {e}")
            return False

    def _pulse(self, name):
        """Raise a bit briefly. The PLC reacts to the rising edge."""
        raised = self.write_node(name, True, ua.VariantType.Boolean)
        time.sleep(PULSE_SECONDS)
        lowered = self.write_node(name, False, ua.VariantType.Boolean)
        return raised and lowered

    def dispatch_work_order(self, wo_id, upper_limit, lower_limit, default_diff):
        """Write the order parameters, then trigger execution."""
        written = self.write_node("Order_ID", wo_id, ua.VariantType.Int32)
        written &= self.write_tolerance_limits(upper_limit, lower_limit, default_diff)
        return written and self._pulse("Start_Order")

    def send_mes_ack(self):
        """Tell the PLC the result is stored, so it can release the carrier."""
        return self._pulse("MES_Ack")

    def write_tolerance_limits(self, upper, lower, default_diff):
        written = self.write_node("Upper_Limit", float(upper), ua.VariantType.Float)
        written &= self.write_node("Lower_Limit", float(lower), ua.VariantType.Float)
        written &= self.write_node("Default_Diff", float(default_diff), ua.VariantType.Float)
        return written
