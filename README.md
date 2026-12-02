# Measuring Station MES

[![CI](https://github.com/nasserwahbeh/measuring-station-mes/actions/workflows/ci.yml/badge.svg)](https://github.com/nasserwahbeh/measuring-station-mes/actions/workflows/ci.yml)

A small manufacturing execution system for an automated quality-control station. It schedules production orders, sends them to a Siemens PLC over OPC UA, stores every measurement, and tracks OEE and process control live.

It comes with a simulated PLC, so you can run all of it without the hardware.

![The dashboard running against the simulated PLC](docs/dashboard.png)

## Try it

You need Python 3.11 or newer.

```bash
git clone https://github.com/nasserwahbeh/measuring-station-mes.git
cd measuring-station-mes
pip install -r requirements.txt
python -m mes --mock
```

Pick a quantity and press **Submit Order**. The station steps through its cycle, and each result appears in the history and on the control chart.

To use a real station, run `python -m mes --endpoint opc.tcp://<plc-ip>:4840`.

## The station

Two distance sensors measure a part on a conveyor carrier. The difference between the readings decides pass or fail, and the result is written to the carrier's RFID tag for the next station.

![The measuring station, with its two distance sensors over the conveyor and the Siemens touch panel](docs/station.jpg)

| Level | What runs there |
| --- | --- |
| Planning | This application: Python, PyQt5, SQLite |
| Supervision | Siemens TP700 touch panel |
| Control | Siemens S7-1500 family PLC (CPU 1512SP F-1 PN) with a nine-state sequence |
| Field | Distance sensors, RFID head, conveyor and stopper |

This repository holds the planning level and the simulated PLC. The PLC program is described in [plc](plc/README.md).

## How it works

```mermaid
flowchart LR
    GUI[Dashboard] --> OM[OrderManager]
    GUI --> QA[QualityAnalytics]
    OM --> DB[(SQLite)]
    QA --> DB
    OM --> UA[OPCUAClient]
    GUI --> UA
    UA <-->|OPC UA| PLC[PLC or simulated PLC]
```

1. An order for *n* parts becomes *n* work orders, sorted by priority and then age.
2. When the station is idle, the next work order's ID and tolerances are written to the PLC, followed by a pulse on `Start_Order`.
3. The PLC moves the carrier in, measures, evaluates, and raises `Measurement_Done`.
4. The MES stores the result, updates OEE and the control chart, and pulses `MES_Ack`.
5. The PLC releases the carrier and goes back to idle.

**The bug worth knowing about.** The first version sent `MES_Ack` once the station was idle again. In automatic mode the PLC only goes idle *after* the acknowledgement, so each side waited for the other and the order never finished. Acknowledging on the rising edge of `Measurement_Done` fixed it, and [a test](tests/test_station.py) now covers it.

<details>
<summary>PLC interface: data block <code>OPCUA_data</code></summary>

| Variable | Type | Written by | Meaning |
| --- | --- | --- | --- |
| `Station_Status` | Int | PLC | 0 idle, 1 carrier incoming, 2 RFID reading, 3 measuring, 4 evaluating, 5 RFID writing, 6 releasing, 7 error, 8 emergency stop |
| `Operating_Mode` | Bool | PLC | True in automatic mode, where the PLC waits for `MES_Ack`. The dashboard shows it as Developer |
| `Carrier_Present` | Bool | PLC | Carrier at the work position |
| `Sensor1_mm`, `Sensor2_mm` | Real | PLC | Distance readings |
| `Differential_mm` | Real | PLC | Difference between the readings |
| `Pass_Fail` | Bool | PLC | True for a pass |
| `Measurement_Done` | Bool | PLC | Result is ready |
| `Error_Code`, `Error_Active` | Int, Bool | PLC | Current fault |
| `Pass_Count`, `Fail_Count` | DInt | PLC | Running totals |
| `Order_ID` | DInt | MES | Work order to run |
| `Upper_Limit`, `Lower_Limit`, `Default_Diff` | Real | MES | Tolerances |
| `Start_Order` | Bool | MES | Rising edge starts the cycle |
| `MES_Ack` | Bool | MES | Rising edge releases the carrier |

In TIA Portal, enable the CPU's OPC UA server and make the block accessible from OPC UA.

</details>

## Tests

```bash
pip install -r requirements-dev.txt
pytest
ruff check .
```

The tests cover scheduling, OEE and the control chart. They also run the real dashboard against the simulated PLC over an OPC UA connection.

## Limits

- The system was demonstrated on the physical station in April 2026. The simulated PLC was reworked and the automated tests were added afterwards, and that version has not been run on the hardware.
- Cancelling a work order the station has already started only cancels it in the MES. The PLC finishes its cycle.
- The OPC UA connection is unencrypted and has no login. Keep it on an isolated network.

## Credits

Built by **Nasser Wahbeh** and **Nicholas Latim** as a two-person project for CMPE 301 at the University of British Columbia, January to April 2026. The station is part of the university's Festo CP Lab.

[MIT licence](LICENSE).
