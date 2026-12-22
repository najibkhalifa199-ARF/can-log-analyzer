"""Checks on a decoded log: message timing, bus load and suspicious values."""
from __future__ import annotations

from dataclasses import dataclass
from statistics import fmean, median

from .decode import DecodedLog, Signal, Stream

GAP_FACTOR = 3  # a message is "lost" when the gap is more than 3 cycles


@dataclass
class Finding:
    level: str  # "critical", "warning" or "info"
    title: str
    detail: str


@dataclass
class Timing:
    count: int
    expected: float | None
    mean: float | None
    shortest: float | None
    longest: float | None


def cycle_of(stream: Stream, signal: Signal) -> float | None:
    """How often a signal is sent: the DBC cycle time, or the median gap in the log if that is longer.

    A multiplexed signal is not in every frame, so its own cycle is longer than the message cycle.
    """
    gaps = [b - a for a, b in zip(signal.times, signal.times[1:])]
    measured = median(gaps) if len(gaps) >= 5 else None
    return max(filter(None, (stream.cycle_time, measured)), default=None)


def timing(stream: Stream) -> Timing:
    gaps = [b - a for a, b in zip(stream.times, stream.times[1:])]
    if not gaps:
        return Timing(len(stream.times), stream.cycle_time, None, None, None)
    return Timing(len(stream.times), stream.cycle_time, fmean(gaps), min(gaps), max(gaps))


def dropouts(stream: Stream, log_end: float) -> list[tuple[float, float]]:
    """(start, length) of each time a cyclic message with a DBC cycle time went silent."""
    if not stream.cycle_time:
        return []
    ends = stream.times[1:] + [log_end]
    return [(a, b - a) for a, b in zip(stream.times, ends) if b - a > GAP_FACTOR * stream.cycle_time]


def bus_load(wire: list[tuple[float, int]], duration: float, bitrate: int, window: float = 0.5):
    """[(time, percent)] for each full window. Uses worst-case bit stuffing."""
    count = int(duration / window)
    bits = [0] * count
    for t, size in wire:
        index = int(t / window)
        if index < count:
            bits[index] += size
    return [(round(i * window, 3), 100 * b / (bitrate * window)) for i, b in enumerate(bits)]


def out_of_range(signal: Signal) -> list[tuple[float, float]]:
    low, high = signal.minimum, signal.maximum
    if low is None or high is None or low == high:
        return []
    return [(t, v) for t, v in zip(signal.times, signal.values) if v is not None and not low <= v <= high]


def find_problems(log: DecodedLog, bitrate: int) -> list[Finding]:
    found: list[Finding] = []
    for s in log.streams.values():
        label = f"{s.name} ({s.id_text})"
        if s.name is None:
            found.append(Finding("info", f"Unknown CAN ID {s.id_text}",
                                 f"{len(s.times)} frames on channel {s.channel}. The ID is not in the DBC."))
            continue
        lost = dropouts(s, log.duration)
        if lost:
            start, length = max(lost, key=lambda g: g[1])
            found.append(Finding("critical", f"{label} stopped " + ("once" if len(lost) == 1 else f"{len(lost)} times"),
                                 f"Longest silence: {length * 1000:.0f} ms at t = {start:.2f} s. "
                                 f"Expected every {s.cycle_time * 1000:.0f} ms."))
        if s.short_frames:
            found.append(Finding("warning", f"{label} has short frames",
                                 f"{s.short_frames} frames have fewer than {s.expected_length} bytes."))
        if s.decode_errors:
            found.append(Finding("warning", f"{label} could not be decoded",
                                 f"{s.decode_errors} frames do not match the DBC layout."))
        for sig in s.signals.values():
            bad = out_of_range(sig)
            if bad:
                t, v = bad[0]
                found.append(Finding("warning", f"{sig.name} is out of range",
                                     f"{len(bad)} sample(s). First: {v:g} {sig.unit} at t = {t:.2f} s. "
                                     f"Allowed: {sig.minimum:g} to {sig.maximum:g} {sig.unit}."))
            missing = [t for t, v in zip(sig.times, sig.values) if v is None]
            if missing:
                found.append(Finding("warning", f"{sig.name} is not available",
                                     f"{len(missing)} sample(s) carry the J1939 'not available' or 'error' value. "
                                     f"First at t = {missing[0]:.2f} s."))
    for channel, wire in log.wire.items():
        peak = max((p for _, p in bus_load(wire, log.duration, bitrate)), default=0)
        if peak > 100:
            found.append(Finding("critical", f"Channel {channel}: bus load is above 100%",
                                 f"Peak {peak:.0f}%. Check the --bitrate option; this log needs a faster bus."))
        elif peak > 60:
            found.append(Finding("warning", f"Channel {channel}: high bus load", f"Peak {peak:.0f}%."))
    if log.error_frames:
        found.append(Finding("critical", "Error frames on the bus", f"{log.error_frames} error frames."))
    if log.fd_frames:
        found.append(Finding("info", "CAN FD frames are not in the bus load",
                             f"{log.fd_frames} CAN FD frames were decoded, but the load is for classic CAN only."))
    if log.missing_messages:
        found.append(Finding("info", "Messages in the DBC but not in the log", ", ".join(log.missing_messages)))
    order = {"critical": 0, "warning": 1, "info": 2}
    return sorted(found, key=lambda f: order[f.level])
