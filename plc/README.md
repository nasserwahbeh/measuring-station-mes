# PLC program

The control level of the station, written in Siemens TIA Portal V16 for a CPU 1512SP F-1 PN with a TP700 Comfort touch panel.

The TIA Portal archive is not published. It bundles Siemens device files, blocks supplied by the course, and certificates from the lab's PLC. Exports of our own blocks will go in this folder.

## Blocks

| Block | Origin | What it does |
| --- | --- | --- |
| Station sequence | Ours | Steps a carrier through the states below and handles the MES handshakes |
| `start_stop_control` | Ours | Combines the physical and touch-panel buttons, and drives the lamps |
| `validate_piece_measuring` | Ours | Checks that a part is on the carrier |
| `scale_measurement` | Ours | Converts both sensor readings to millimetres |
| `subtract` | Ours | Computes the difference between the readings |
| `SCALE_xBit` | Course | Scales one analogue value |
| `LIOLink_RF200_ReadTag`, `LIOLink_RF200_WriteTag` | Siemens library | Read and write the carrier's RFID tag |

## Sequence

| State | Step | Moves on when |
| --- | --- | --- |
| 0 | Idle | An order starts |
| 1 | Carrier incoming | The carrier reaches the work position |
| 2 | RFID reading | The tag has been read |
| 3 | Measuring | Both readings are in |
| 4 | Evaluating | The difference has been compared with the limits |
| 5 | RFID writing | The result is on the tag |
| 6 | Releasing | The MES acknowledges, in automatic mode |
| 7 | Error | The fault is reset |
| 8 | Emergency stop | The stop is released and reset |

The MES reads and writes the data block `OPCUA_data`. Its variables are listed in the [main README](../README.md#how-it-works).
