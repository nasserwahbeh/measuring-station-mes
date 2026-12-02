# PLC program

The control level of the station: a Siemens CPU 1512SP F-1 PN with a TP700 Comfort touch panel, programmed in TIA Portal V16.

This page summarises our design specification. The TIA Portal project itself is not published, because it bundles Siemens device files, a block supplied by the course, and certificates from the lab's PLC.

## Sequence

The main sequence is written in GRAPH, Siemens' sequential function chart language. It is the only block that drives the conveyor and the stopper. The number in each state is what the MES reads as `Station_Status`.

```mermaid
stateDiagram-v2
    state "0 Idle" as S0
    state "1 Carrier incoming" as S1
    state "2 RFID reading" as S2
    state "3 Measuring" as S3
    state "4 Evaluating" as S4
    state "5 RFID writing" as S5
    state "6 Releasing" as S6
    state "7 Error" as S7
    state "8 Emergency stop" as S8
    [*] --> S0
    S0 --> S1: carrier at the belt entry
    S1 --> S2: carrier at the stopper
    S2 --> S3: tag read within 1 s
    S3 --> S4: part present, measured within 3 s
    S4 --> S5: result stored
    S5 --> S6: tag written, exit clear, MES acknowledged
    S6 --> S0: carrier has left
    S2 --> S7: read failed
    S3 --> S7: no part, or timeout
    S5 --> S7: write failed
    S7 --> S0: fault cleared and reset
    S8 --> S0: button released and reset
```

- **Emergency stop** can interrupt any state. It is checked before every step, so all motion outputs switch off within one PLC scan. Releasing the button is not enough to restart: the operator must also press reset.
- **Acknowledgement** is only needed in automatic mode, and the PLC carries on by itself after 5 seconds without one. In manual mode the carrier leaves as soon as its tag is written.
- **After a fault** the belt stops, the stopper holds the carrier, and the red lamp flashes until the operator resets the station.

| Error code | Meaning |
| --- | --- |
| 1 | The RFID tag could not be read or written |
| 2 | The measurement took longer than 3 seconds |
| 3 | There is no part on the carrier |

## Blocks

The PLC calls these in a fixed order on every scan: sensors first, then the buttons and emergency stop, then the sequence. The sequence therefore always works with values from the current scan.

| Block | Language | Origin | What it does |
| --- | --- | --- | --- |
| `scale_measurement` | Ladder | Ours, following the course guide | Converts both sensor readings to millimetres |
| `subtract` | | Ours | Computes the difference between the readings |
| `start_stop_control` | Ladder | Ours | Combines the physical and touch-panel buttons, and drives the start and reset lamps |
| Main sequence | GRAPH | Ours | Runs the states above and the handshakes with the MES |
| `validate_piece_measuring` | | Ours | Checks that a part is on the carrier, called while measuring |
| `SCALE_xBit` | SCL | Course | Scales one 12-bit analogue value |
| `LIOLink_RF200_ReadTag`, `LIOLink_RF200_WriteTag` | | Siemens library | Read and write the carrier's RFID tag |

## Touch panel

![The touch panel on the station, showing the mode switch, the start, stop and reset buttons, and the emergency stop](../docs/touch-panel.jpg)

The panel has one screen, where the two operating modes are labelled Production and Developer. Its buttons write to a data block and never to an output, and the PLC combines them with the physical buttons.

## Data on the carrier

Ten bytes on the RFID tag travel with the part. The format was agreed with the teams running the stations before and after ours.

| Bytes | Content | Written by |
| --- | --- | --- |
| 0–1 | Order ID | Previous station |
| 2 | Part type | Previous station |
| 3 | Result: 0 not tested, 1 pass, 2 fail | This station |
| 4–7 | Measured difference in millimetres | This station |
| 8–9 | Reserved | Next station |

The variables shared with the MES are in the [main README](../README.md#how-it-works).
