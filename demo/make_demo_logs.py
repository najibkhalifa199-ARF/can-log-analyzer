"""Create the two synthetic demo logs. No real vehicle data is used.

Faults are put in on purpose so the report has something to find:
  car.blf          BrakeData stops for 0.6 s, one coolant spike, one unknown CAN ID
  truck_j1939.asc  wheel speed is "not available" (0xFFFF) for 3 s
"""
import math
import random
from pathlib import Path

import can
import cantools

HERE = Path(__file__).parent
T0 = 1_700_000_000.0  # fixed start time, so the logs are the same on every run


def speed_at(t):
    """A short drive: accelerate, cruise, brake to a stop. Returns km/h."""
    if t < 4:
        return 0.0
    if t < 24:
        return 100 * math.sin((t - 4) / 20 * math.pi / 2)
    if t < 42:
        return 100 + 3 * math.sin((t - 24) / 3)
    if t < 52:
        return max(0.0, (100 + 3 * math.sin(6)) * (1 - (t - 42) / 10))
    return 0.0


def gear_at(v):
    return 0 if v < 1 else next((g for g, top in enumerate((18, 35, 55, 75, 95), 1) if v < top), 6)


def rpm_at(v):
    gear = gear_at(v)
    return 850.0 if gear == 0 else max(900.0, v * (115, 62, 43, 33, 27, 23)[gear - 1])


def schedule(period, duration, rng):
    """Send times with a little jitter, like a real ECU."""
    return [i * period + rng.uniform(0, period * 0.04) for i in range(int(duration / period))]


def write(path, frames):
    frames.sort(key=lambda m: m.timestamp)
    with can.Logger(str(path)) as log:
        for frame in frames:
            log(frame)
    print(f"{path.name}: {len(frames)} frames")


def car():
    db = cantools.database.load_file(HERE / "car.dbc")
    rng, frames = random.Random(1), []

    def add(t, name, **values):
        msg = db.get_message_by_name(name)
        frames.append(can.Message(timestamp=T0 + t, arbitration_id=msg.frame_id, is_extended_id=False,
                                  data=msg.encode(values, strict=False), channel=0))

    for t in schedule(0.010, 60, rng):
        v, dv = speed_at(t), speed_at(t + 0.1) - speed_at(t)
        add(t, "EngineData", EngineSpeed=rpm_at(v) + rng.uniform(-8, 8),
            Throttle=min(100, max(0, 12 + dv * 60 if v and not 42 <= t < 52 else 0)), EngineTorque=max(-60, 20 + dv * 220))
    for t in schedule(0.020, 60, rng):
        if 30.0 <= t < 30.6:
            continue  # fault: the brake ECU is silent
        braking = 42 <= t < 52
        add(t, "BrakeData", VehicleSpeed=speed_at(t), BrakePressed=int(braking),
            BrakePressure=45 + 5 * math.sin(t) if braking else 0)
    for t in schedule(0.100, 60, rng):
        add(t, "GearboxData", Gear=gear_at(speed_at(t)))
    for i, t in enumerate(schedule(0.500, 60, rng)):
        coolant = 205 if i == 70 else 60 + 30 * (1 - math.exp(-t / 20))  # fault: one bad sample
        add(t, "EngineTemps", CoolantTemp=coolant, OilTemp=55 + 35 * (1 - math.exp(-t / 30)))
    for t in schedule(1.0, 60, rng):  # this ID is not in the DBC
        frames.append(can.Message(timestamp=T0 + t, arbitration_id=0x555, is_extended_id=False,
                                  data=[1, 2, 3, 4], channel=0))
    write(HERE / "car.blf", frames)


def truck():
    db = cantools.database.load_file(HERE / "truck_j1939.dbc")
    rng, frames = random.Random(2), []

    def add(t, name, raw):
        msg = db.get_message_by_name(name)
        data = bytearray(b"\xff" * 8)  # J1939 fills unused bytes with 0xFF
        start, size = raw[0], raw[1]
        data[start:start + size] = int(raw[2]).to_bytes(size, "little")
        frames.append(can.Message(timestamp=T0 + t, arbitration_id=msg.frame_id, is_extended_id=True,
                                  data=data, channel=0))

    for t in schedule(0.020, 60, rng):
        add(t, "EEC1", (3, 2, (700 + speed_at(t) * 8 + rng.uniform(-5, 5)) / 0.125))
    for t in schedule(0.100, 60, rng):
        add(t, "CCVS1", (1, 2, 0xFFFF if 35 <= t < 38 else speed_at(t) * 0.85 * 256))
    for t in schedule(1.0, 60, rng):
        add(t, "ET1", (0, 1, 40 + 70 + t / 6))
    write(HERE / "truck_j1939.asc", frames)


if __name__ == "__main__":
    car()
    truck()
