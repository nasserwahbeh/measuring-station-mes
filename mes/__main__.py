"""
Entry point.

    python -m mes --mock                              Simulated PLC, no hardware needed
    python -m mes --endpoint opc.tcp://<plc-ip>:4840  Real station
    python -m mes --offline                           Dashboard and database only
"""
import argparse
import logging
import sys

from PyQt5.QtWidgets import QApplication

from .database_manager import DatabaseManager
from .gui_controller import GUIController
from .mock_plc_server import MockPLC
from .opcua_client import OPCUAClient
from .order_manager import OrderManager
from .quality_analytics import QualityAnalytics
from .station_monitor import StationMonitor

logger = logging.getLogger("mes")


def parse_arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="mes", description="Manufacturing execution system for a measuring station")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--mock", action="store_true", help="start a simulated PLC and use it")
    source.add_argument("--endpoint", help="OPC UA endpoint of the PLC, such as opc.tcp://192.168.0.1:4840")
    source.add_argument("--offline", action="store_true", help="run without a PLC")
    parser.add_argument("--db", default="mes_database.db", help="path to the SQLite database (default: %(default)s)")
    parser.add_argument("--verbose", action="store_true", help="log more detail")
    return parser.parse_args()


def main() -> int:
    arguments = parse_arguments()
    logging.basicConfig(format="%(asctime)s %(levelname)-7s %(name)s: %(message)s")
    logger.setLevel(logging.DEBUG if arguments.verbose else logging.INFO)

    db = DatabaseManager(arguments.db)
    requeued_count = db.requeue_interrupted_work_orders()

    if requeued_count:
        logger.info("%s interrupted work order(s) will be measured again", requeued_count)

    mock = MockPLC() if arguments.mock else None

    if mock:
        mock.start()

    client = OPCUAClient(mock.endpoint if mock else arguments.endpoint or "")
    orders = OrderManager(db, client)
    quality = QualityAnalytics(db)
    monitor = None if arguments.offline else StationMonitor(client, db, orders, quality)

    app = QApplication(sys.argv[:1])
    app.setStyle("Fusion")
    window = GUIController(db, orders, quality, monitor)
    window.show()

    if monitor:
        monitor.start()

    try:
        return app.exec_()
    finally:
        window.stop_refreshing()

        if monitor:
            monitor.stop()

        if mock:
            mock.stop()

        db.close()


if __name__ == "__main__":
    sys.exit(main())
