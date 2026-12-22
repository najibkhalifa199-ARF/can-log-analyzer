import csv
import sys
from pathlib import Path

import can
import pytest

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

from canreport.analyze import bus_load, cycle_of, dropouts, find_problems  # noqa: E402
from canreport.cli import main  # noqa: E402
from canreport.decode import decode_log, frame_bits, j1939_pgn  # noqa: E402
from canreport.report import downsample, segments  # noqa: E402

DEMO = ROOT / "demo"


@pytest.fixture(scope="module")
def car():
    return decode_log(DEMO / "car.blf", DEMO / "car.dbc")


@pytest.fixture(scope="module")
def truck():
    return decode_log(DEMO / "truck_j1939.asc", DEMO / "truck_j1939.dbc")


def signal(log, name):
    return next(s.signals[name] for s in log.streams.values() if name in s.signals)


def write_log(path, frames):
    with can.Logger(str(path)) as log:
        for t, frame_id, data in frames:
            log(can.Message(timestamp=1000 + t, arbitration_id=frame_id, data=data, is_extended_id=False, channel=0))
    return path


def test_decodes_known_bytes(tmp_path):
    # 0x2710 = 10000, times 0.01 = 100.00 km/h. Byte 2 bit 0 = brake pressed.
    log = decode_log(write_log(tmp_path / "a.asc", [(0, 416, bytes.fromhex("10270132"))]), DEMO / "car.dbc")
    assert signal(log, "VehicleSpeed").values == [100.0]
    assert signal(log, "BrakePressed").values == [1]
    assert signal(log, "BrakePressure").values == [50]


def test_signed_signal(tmp_path):
    log = decode_log(write_log(tmp_path / "a.asc", [(0, 200, bytes.fromhex("0000009CFF000000"))]), DEMO / "car.dbc")
    assert signal(log, "EngineTorque").values == [pytest.approx(-10.0)]


def test_finds_every_planted_fault(car):
    titles = [f.title for f in find_problems(car, 500_000)]
    assert titles == ["BrakeData (0x1A0) stopped once", "CoolantTemp is out of range", "Unknown CAN ID 0x555"]


def test_dropout_position(car):
    brake = next(s for s in car.streams.values() if s.name == "BrakeData")
    [(start, length)] = dropouts(brake, car.duration)
    assert start == pytest.approx(29.98, abs=0.01)
    assert length == pytest.approx(0.62, abs=0.01)


def test_message_that_never_comes_back_is_a_dropout(tmp_path):
    frames = [(i * 0.02, 416, bytes(4)) for i in range(50)] + [(i * 0.01, 200, bytes(8)) for i in range(500)]
    log = decode_log(write_log(tmp_path / "a.asc", sorted(frames)), DEMO / "car.dbc")
    assert find_problems(log, 500_000)[0].title.startswith("BrakeData")


def test_short_frame_is_reported(tmp_path):
    log = decode_log(write_log(tmp_path / "a.asc", [(0, 416, b"\x10\x27")]), DEMO / "car.dbc")
    assert signal(log, "VehicleSpeed").values == [100.0]
    assert any("short frames" in f.title for f in find_problems(log, 500_000))


def test_j1939_pgn():
    assert j1939_pgn(0x0CF00400) == 61444  # EEC1, PDU2
    assert j1939_pgn(0x18EA1100) == 59904  # request, PDU1: the destination 0x11 is removed


def test_j1939_matches_any_source_address(tmp_path):
    path = tmp_path / "a.asc"
    with can.Logger(str(path)) as log:  # EEC1 from source address 0x03, not 0x00
        log(can.Message(timestamp=1, arbitration_id=0x0CF00403, data=bytes.fromhex("FFFFFF0032FFFFFF")))
    assert signal(decode_log(path, DEMO / "truck_j1939.dbc"), "EngineSpeed").values == [1600.0]


def test_j1939_not_available(truck):
    speed = signal(truck, "WheelBasedVehicleSpeed")
    missing = [t for t, v in zip(speed.times, speed.values) if v is None]
    assert len(missing) == 30
    assert 35 <= missing[0] < 35.1


def test_frame_bits():
    assert frame_bits(8, False) == 135  # known worst case of an 11-bit frame with 8 bytes
    assert frame_bits(8, True) == 160   # and of a 29-bit frame


def test_bus_load():
    wire = [(i * 0.01, 135) for i in range(100)]  # 100 frames/s * 135 bit = 13.5 kbit/s
    assert [p for _, p in bus_load(wire, 1.0, 500_000)] == pytest.approx([2.7, 2.7])


def test_downsample_keeps_a_spike():
    points = [[i, 0] for i in range(10_000)]
    points[5555] = [5555, 99]
    small = downsample(points, 200)
    assert [5555, 99] in small and len(small) <= 202
    assert small == sorted(small)


def test_chart_breaks_at_the_gap(car):
    assert len(segments(signal(car, "VehicleSpeed"), 0.02)) == 2


def test_command_line(tmp_path, capsys):
    assert main([str(DEMO / "car.blf"), str(DEMO / "car.dbc"), "-o", str(tmp_path)]) == 0
    with open(tmp_path / "car_table.csv", encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))
    speed = "BrakeData.VehicleSpeed [km/h]"
    assert rows[350][speed] and float(rows[350][speed]) == pytest.approx(100, abs=4)
    assert rows[304]["time_s"] == "30.400" and rows[304][speed] == ""  # the message is lost here
    assert "/*DATA*/null" not in (tmp_path / "car_report.html").read_text(encoding="utf-8")


def test_text_from_the_dbc_cannot_break_the_report(tmp_path):
    bad = (DEMO / "car.dbc").read_text().replace('"km/h"', '"</script><b>"')
    (tmp_path / "bad.dbc").write_text(bad)
    assert main([str(DEMO / "car.blf"), str(tmp_path / "bad.dbc"), "-o", str(tmp_path)]) == 0
    html = (tmp_path / "car_report.html").read_text(encoding="utf-8")
    assert html.count("</script>") == 1


def test_wrong_file(tmp_path, capsys):
    (tmp_path / "x.dbc").write_text("this is not a DBC")
    assert main([str(DEMO / "car.blf"), str(tmp_path / "x.dbc")]) == 1
    assert "Cannot read the input" in capsys.readouterr().err


def test_csv_keeps_large_numbers(tmp_path):
    (tmp_path / "odo.dbc").write_text('VERSION ""\nNS_ :\nBS_:\nBU_: A\nBO_ 1 Odo: 4 A\n SG_ Metres : 0|32@1+ (1,0) [0|0] "m" A\n')
    write_log(tmp_path / "odo.asc", [(0, 1, (123456789).to_bytes(4, "little"))])
    assert main([str(tmp_path / "odo.asc"), str(tmp_path / "odo.dbc"), "-o", str(tmp_path)]) == 0
    for name in ("odo_samples.csv", "odo_table.csv"):
        assert "123456789" in (tmp_path / name).read_text(encoding="utf-8-sig")


def test_multiplexed_signals(tmp_path):
    (tmp_path / "m.dbc").write_text(
        'VERSION ""\nNS_ :\nBS_:\nBU_: A\nBO_ 1 Cells: 2 A\n SG_ Page M : 0|8@1+ (1,0) [0|7] "" A\n'
        + "".join(f' SG_ Cell{i} m{i} : 8|8@1+ (0.1,0) [0|25] "V" A\n' for i in range(8))
        + 'BA_DEF_ BO_ "GenMsgCycleTime" INT 0 65535;\nBA_DEF_DEF_ "GenMsgCycleTime" 0;\nBA_ "GenMsgCycleTime" BO_ 1 10;\n')
    frames = [(i * 0.01, 1, bytes([i % 8, 30 + i % 8])) for i in range(400)]
    log = decode_log(write_log(tmp_path / "m.asc", frames), tmp_path / "m.dbc")
    [stream] = log.streams.values()
    cell = stream.signals["Cell3"]
    assert cell.values == pytest.approx([3.3] * 50)
    assert len(segments(cell, cycle_of(stream, cell))) == 1  # no false gaps
