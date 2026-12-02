"""
Entry point.

    python -m mes --mock                              Simulated PLC, no hardware needed
    python -m mes --endpoint opc.tcp://<plc-ip>:4840  Real station
    python -m mes --offline                           Dashboard and database only
"""
import argparse
import sys

from PyQt5.QtWidgets import QApplication

from .database_manager import DatabaseManager
from .gui_controller import GUIController
from .mock_plc_server import MockPLC
from .opcua_client import OPCUAClient
from .order_manager import OrderManager
from .quality_analytics import QualityAnalytics


def parse_args():
    parser = argparse.ArgumentParser(prog="mes", description="MES for the measuring station")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--mock", action="store_true", help="start a simulated PLC and use it")
    source.add_argument("--endpoint", help="OPC UA endpoint of the PLC")
    source.add_argument("--offline", action="store_true", help="run without a PLC")
    parser.add_argument("--db", default="mes_database.db", help="path to the SQLite database")
    return parser.parse_args()


def main():
    args = parse_args()
    db = DatabaseManager(args.db)

    mock = None
    if args.mock:
        mock = MockPLC()
        mock.start()

    opcua = OPCUAClient(mock.endpoint if mock else args.endpoint or "opc.tcp://127.0.0.1:4840")
    if not args.offline:
        try:
            opcua.connect()
        except Exception as e:
            print(f"[Main] Could not connect to the PLC: {e}")
            print("[Main] Continuing without live data")

    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    window = GUIController(db, opcua, OrderManager(db, opcua), QualityAnalytics(db))
    window.show()
    exit_code = app.exec_()

    window.stop_polling()
    if opcua.connected:
        opcua.disconnect()
    if mock:
        mock.stop()
    db.close()
    sys.exit(exit_code)


if __name__ == "__main__":
    main()
