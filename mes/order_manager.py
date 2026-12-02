"""
OrderManager Module
Creates production orders, generates work orders, schedules execution,
manages order lifecycle, handles cancellation and re-prioritization.
"""
from .database_manager import DatabaseManager
from .opcua_client import OPCUAClient

DEFAULT_TOLERANCES = {
    "upper_limit": 1.5,
    "lower_limit": 0.5,
    "default_diff": 1.0,
}

MEASURING_WORK_PLAN_ID = 9007


class OrderManager:
    def __init__(self, db: DatabaseManager, opcua: OPCUAClient):
        self.db = db
        self.opcua = opcua
        self.current_wo_id = None
        self.tolerances = dict(DEFAULT_TOLERANCES)

    def create_production_order(self, part_number, quantity, priority):
        if quantity < 1 or quantity > 100:
            raise ValueError("Quantity must be between 1 and 100")
        if priority not in ('Low', 'Normal', 'High'):
            raise ValueError("Priority must be Low, Normal, or High")

        order_id = self.db.insert_production_order(part_number, quantity, priority)
        print(f"[OrderManager] Created production order {order_id}: "
              f"part={part_number}, qty={quantity}, priority={priority}")

        for _ in range(quantity):
            wo_id = self.db.insert_work_order(order_id, MEASURING_WORK_PLAN_ID)
            print(f"[OrderManager]   Generated work order {wo_id}")

        return order_id

    def get_next_work_order(self):
        return self.db.get_next_scheduled_work_order()

    def try_dispatch(self):
        if self.current_wo_id is not None:
            return False

        if not self.opcua.connected:
            return False

        if not self.opcua.is_station_idle():
            return False

        wo = self.get_next_work_order()
        if wo is None:
            return False

        wo_id = wo['wo_id']
        part_number = wo['part_number']

        success = self.opcua.dispatch_work_order(
            wo_id=wo_id,
            upper_limit=self.tolerances['upper_limit'],
            lower_limit=self.tolerances['lower_limit'],
            default_diff=self.tolerances['default_diff'],
        )

        if success:
            self.current_wo_id = wo_id
            self.db.update_work_order_status(wo_id, 'In Progress')
            self.db.update_production_order_status(wo['order_id'], 'In Progress')
            print(f"[OrderManager] Dispatched WO {wo_id} (part {part_number})")
            return True
        else:
            print(f"[OrderManager] Failed to dispatch WO {wo_id}")
            return False

    def on_measurement_complete(self, sensor1, sensor2, differential, pass_fail_bool):
        if self.current_wo_id is None:
            print("[OrderManager] WARNING: measurement complete but no active WO")
            return

        wo_id = self.current_wo_id
        pass_fail = "Pass" if pass_fail_bool else "Fail"

        self.db.insert_measurement_result(
            wo_id=wo_id,
            sensor1=sensor1,
            sensor2=sensor2,
            differential=differential,
            upper_limit=self.tolerances['upper_limit'],
            lower_limit=self.tolerances['lower_limit'],
            pass_fail=pass_fail,
        )

        status = 'Complete' if pass_fail == 'Pass' else 'Failed'
        self.db.update_work_order_status(wo_id, status)
        self._complete_parent_if_finished(wo_id)

        print(f"[OrderManager] WO {wo_id} -> {status} "
              f"(S1={sensor1:.2f}, S2={sensor2:.2f}, Diff={differential:.2f}, {pass_fail})")

        self.opcua.send_mes_ack()
        self.current_wo_id = None

        return wo_id

    def _complete_parent_if_finished(self, wo_id):
        order_id = self.db.get_work_order(wo_id)['order_id']
        self.db.complete_production_order_if_finished(order_id)

    def cancel_work_order(self, wo_id):
        """Cancel a pending or in-progress work order."""
        self.db.cancel_work_order(wo_id)
        self._complete_parent_if_finished(wo_id)
        if self.current_wo_id == wo_id:
            self.current_wo_id = None
        print(f"[OrderManager] Cancelled WO {wo_id}")

    def set_tolerances(self, upper, lower, default_diff):
        if upper <= default_diff or default_diff <= lower or lower <= 0:
            raise ValueError("Must satisfy: upper > default > lower > 0")
        self.tolerances['upper_limit'] = upper
        self.tolerances['lower_limit'] = lower
        self.tolerances['default_diff'] = default_diff
        print(f"[OrderManager] Tolerances updated: upper={upper}, lower={lower}, diff={default_diff}")
