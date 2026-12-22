"""Write decoded signals to CSV."""
from __future__ import annotations

import csv
from pathlib import Path

from .analyze import GAP_FACTOR, cycle_of
from .decode import DecodedLog


def write_samples(log: DecodedLog, path: Path) -> int:
    """One row per decoded sample, sorted by time."""
    rows = []
    for s in log.streams.values():
        for sig in s.signals.values():
            for t, v in zip(sig.times, sig.values):
                label = sig.choices.get(int(v), "") if v is not None and sig.choices else ""
                rows.append((t, s.channel, s.id_text, s.name, sig.name, "" if v is None else f"{v:.12g}", sig.unit, label))
    rows.sort(key=lambda r: r[0])
    with open(path, "w", newline="", encoding="utf-8-sig") as f:  # the BOM makes Excel read UTF-8
        out = csv.writer(f)
        out.writerow(["time_s", "channel", "can_id", "message", "signal", "value", "unit", "label"])
        out.writerows((f"{r[0]:.6f}", *r[1:]) for r in rows)
    return len(rows)


def write_table(log: DecodedLog, path: Path, step: float) -> int:
    """One column per signal and one row per time step. Holds the last value.

    A cell is empty before the first sample and while the message is lost.
    """
    columns = [(s, sig) for s in log.streams.values() for sig in s.signals.values()]
    names = [f"{s.name}.{sig.name}" for s, sig in columns]
    for i, (s, sig) in enumerate(columns):  # the same message from two senders needs its ID
        if names.count(f"{s.name}.{sig.name}") > 1:
            names[i] = f"{s.name}@{s.channel}:{s.id_text}.{sig.name}"
    holds = [GAP_FACTOR * cycle if (cycle := cycle_of(s, sig)) else float("inf") for s, sig in columns]
    position = [-1] * len(columns)
    count = int(log.duration / step + 1e-9) + 1
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        out = csv.writer(f)
        out.writerow(["time_s"] + [f"{n} [{sig.unit}]" if sig.unit else n for n, (_, sig) in zip(names, columns)])
        for row_index in range(count):
            t = row_index * step
            row = [f"{t:.3f}"]
            for i, (_, sig) in enumerate(columns):
                while position[i] + 1 < len(sig.times) and sig.times[position[i] + 1] <= t + 1e-9:
                    position[i] += 1
                p = position[i]
                fresh = p >= 0 and t - sig.times[p] <= holds[i] and sig.values[p] is not None
                row.append(f"{sig.values[p]:.12g}" if fresh else "")
            out.writerow(row)
    return count
