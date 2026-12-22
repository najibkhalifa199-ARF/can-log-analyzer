"""Build a single-file HTML report. It works offline and needs no extra files."""
from __future__ import annotations

import json
from pathlib import Path
from statistics import fmean

from .analyze import GAP_FACTOR, bus_load, cycle_of, timing
from .decode import DecodedLog, Signal

MAX_POINTS = 700  # per chart


def downsample(points: list, limit: int) -> list:
    """Keep the lowest and highest point of each bucket, so short spikes stay visible."""
    if len(points) <= limit:
        return points
    buckets = max(1, limit // 2)
    kept = [points[0]]
    for i in range(buckets):
        part = points[i * len(points) // buckets:(i + 1) * len(points) // buckets]
        low, high = min(part, key=lambda p: p[1]), max(part, key=lambda p: p[1])
        kept += sorted([low, high]) if low != high else [low]
    kept.append(points[-1])
    return [p for i, p in enumerate(kept) if i == 0 or p != kept[i - 1]]


def segments(signal: Signal, cycle: float | None) -> list[list]:
    """Split a signal where data is missing, so a chart never draws a line across a gap."""
    limit = GAP_FACTOR * cycle if cycle else float("inf")
    parts, current = [], []
    for t, v in zip(signal.times, signal.values):
        if current and (v is None or t - current[-1][0] > limit):
            parts.append(current)
            current = []
        if v is not None:
            current.append([round(t, 4), round(float(v), 4)])
    if current:
        parts.append(current)
    total = sum(map(len, parts)) or 1
    return [downsample(p, max(4, MAX_POINTS * len(p) // total)) for p in parts]


def build_data(log: DecodedLog, problems, bitrate: int) -> dict:
    signals, messages = [], []
    for s in sorted(log.streams.values(), key=lambda s: (s.channel, s.frame_id)):
        tm = timing(s)
        ms = lambda x: None if x is None else round(x * 1000, 1)
        messages.append([s.id_text, s.name or "Not in DBC", s.channel, tm.count, ms(tm.expected),
                         ms(tm.mean), ms(tm.shortest), ms(tm.longest)])
        for sig in s.signals.values():
            known = [v for v in sig.values if v is not None]
            signals.append({
                "name": sig.name, "message": s.name, "id": s.id_text, "unit": sig.unit,
                "choices": sig.choices, "step": bool(sig.choices), "segments": segments(sig, cycle_of(s, sig)),
                "stats": [min(known), fmean(known), max(known), len(known)] if known else None,
            })
    loads = {c: bus_load(w, log.duration, bitrate) for c, w in sorted(log.wire.items())}
    return {
        "source": log.source, "duration": log.duration, "frames": log.frames, "bitrate": bitrate,
        "known": sum(1 for s in log.streams.values() if s.name), "ids": len(log.streams),
        "problems": [[f.level, f.title, f.detail] for f in problems],
        "signals": signals, "messages": messages, "load": loads,
        "peak": max((p for load in loads.values() for _, p in load), default=None),
    }


def write_report(log: DecodedLog, problems, bitrate: int, path: Path) -> None:
    # "<" is escaped so that text from a DBC can never close the script tag.
    data = json.dumps(build_data(log, problems, bitrate)).replace("<", "\\u003c")
    template = (Path(__file__).parent / "report.html").read_text(encoding="utf-8")
    path.write_text(template.replace("/*DATA*/null", data), encoding="utf-8")
