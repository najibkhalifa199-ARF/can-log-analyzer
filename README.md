# CAN log analyzer

Turns a raw CAN log and a DBC file into readable signals, CSV files and an HTML report.

![Report for the demo log](docs/report.png)

## What it does

- Reads Vector `.blf` and `.asc`, PEAK `.trc`, ASAM `.mf4`, and candump `.log` files
- Decodes every signal in the DBC: scaling, signed values, multiplexing and value names
- Supports J1939: finds messages by PGN for any source address, and knows "not available" values
- Finds problems: lost messages, values out of range, unknown CAN IDs, short frames, high bus load
- Writes two CSV files for Excel or MATLAB, and one HTML report that works offline

## Run it

Needs Python 3.10 or newer.

```
pip install -r requirements.txt
python -m canreport demo/car.blf demo/car.dbc
python -m canreport demo/truck_j1939.asc demo/truck_j1939.dbc --bitrate 250000
```

The files go to `output/`:

| File | Content |
|---|---|
| `car_report.html` | Findings, bus load, a chart per signal, message timing |
| `car_samples.csv` | One row per decoded sample |
| `car_table.csv` | One column per signal, one row every 0.1 s (change it with `--step`) |

## The demo data

The logs are **synthetic**. `demo/make_demo_logs.py` creates them and puts in known faults.
The tests check that the tool finds each one:

| Planted fault | What the report says |
|---|---|
| The brake ECU is silent for 0.6 s | `BrakeData (0x1A0) stopped once` |
| One wrong coolant sample | `CoolantTemp is out of range` |
| An ID that is not in the DBC | `Unknown CAN ID 0x555` |
| Wheel speed sends `0xFFFF` (J1939) | `WheelBasedVehicleSpeed is not available` |

## How it works

| File | Job |
|---|---|
| `canreport/decode.py` | Reads frames, finds the DBC message, decodes the signals |
| `canreport/analyze.py` | Timing, dropouts, bus load, range checks |
| `canreport/export.py` | CSV files |
| `canreport/report.py`, `report.html` | HTML report |

A message counts as lost after 3 missed cycles (`GenMsgCycleTime` in the DBC).
Bus load uses the worst-case number of stuff bits, so the real load is a little lower.

## Limits

- Bus load covers classic CAN only. CAN FD frames are decoded but not counted.
- J1939 multi-packet messages (transport protocol) are not put back together.
- The whole log is loaded into memory.

## Tests

```
pip install pytest
python -m pytest
```
