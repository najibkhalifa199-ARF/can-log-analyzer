"""Read a CAN log and turn raw frames into physical signal values."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import can
import cantools


@dataclass
class Signal:
    """One decoded signal over time. A value of None means 'not available'."""
    name: str
    unit: str
    minimum: float | None
    maximum: float | None
    choices: dict[int, str]
    times: list[float] = field(default_factory=list)
    values: list[float | None] = field(default_factory=list)


@dataclass
class Stream:
    """All frames with one CAN ID on one channel."""
    channel: str
    frame_id: int
    extended: bool
    name: str | None = None          # None: the ID is not in the DBC
    cycle_time: float | None = None  # seconds, from GenMsgCycleTime
    expected_length: int | None = None
    times: list[float] = field(default_factory=list)
    short_frames: int = 0
    decode_errors: int = 0
    signals: dict[str, Signal] = field(default_factory=dict)

    @property
    def id_text(self) -> str:
        return f"0x{self.frame_id:08X}" if self.extended else f"0x{self.frame_id:03X}"


@dataclass
class DecodedLog:
    source: str
    start: float = 0.0
    duration: float = 0.0
    frames: int = 0
    error_frames: int = 0
    fd_frames: int = 0
    streams: dict[tuple, Stream] = field(default_factory=dict)
    # (time, bits) of every classic CAN frame, per channel. Used for bus load.
    wire: dict[str, list[tuple[float, int]]] = field(default_factory=dict)
    missing_messages: list[str] = field(default_factory=list)  # in the DBC, never in the log


def j1939_pgn(frame_id: int) -> int:
    """Parameter group number of a 29-bit ID. For PDU1 the destination is not part of it."""
    pgn = (frame_id >> 8) & 0x3FFFF
    return pgn & 0x3FF00 if (pgn >> 8) & 0xFF < 240 else pgn


def frame_bits(length: int, extended: bool) -> int:
    """Worst-case length of a classic CAN data frame: stuff bits and interframe space included."""
    fixed, stuffable = (67, 54) if extended else (47, 34)
    return fixed + 8 * length + (stuffable + 8 * length - 1) // 4


class Matcher:
    """Find the DBC message for a frame: by exact ID, or by PGN for J1939."""

    def __init__(self, database):
        self.exact = {(m.frame_id, m.is_extended_frame): m for m in database.messages}
        self.by_pgn = {j1939_pgn(m.frame_id): m for m in database.messages if m.protocol == "j1939"}

    def find(self, frame_id: int, extended: bool):
        message = self.exact.get((frame_id, extended))
        if message is None and extended:
            message = self.by_pgn.get(j1939_pgn(frame_id))
        return message


def _j1939_unavailable(signal, raw) -> bool:
    """J1939 uses 0xFE.. (error) and 0xFF.. (not available) as the top byte of a value."""
    return signal.length in (8, 16, 24, 32) and not signal.choices and int(raw) >> (signal.length - 8) >= 0xFE


def decode_log(log_path: str | Path, dbc_path: str | Path) -> DecodedLog:
    database = cantools.database.load_file(str(dbc_path))
    matcher = Matcher(database)
    log = DecodedLog(source=Path(log_path).name)
    first = last = None
    seen = set()

    with can.LogReader(str(log_path)) as reader:
        for frame in reader:
            first = frame.timestamp if first is None else first
            t = frame.timestamp - first
            last = t if last is None else max(last, t)
            log.frames += 1
            if frame.is_error_frame:
                log.error_frames += 1
                continue
            channel = "0" if frame.channel is None else str(frame.channel)
            if frame.is_fd:
                log.fd_frames += 1
            else:
                length = 0 if frame.is_remote_frame else len(frame.data)
                log.wire.setdefault(channel, []).append((t, frame_bits(length, frame.is_extended_id)))
            if frame.is_remote_frame:
                continue

            key = (channel, frame.arbitration_id, frame.is_extended_id)
            message = matcher.find(frame.arbitration_id, frame.is_extended_id)
            stream = log.streams.get(key)
            if stream is None:
                stream = log.streams[key] = Stream(channel, frame.arbitration_id, frame.is_extended_id)
                if message is not None:
                    stream.name = message.name
                    stream.cycle_time = message.cycle_time / 1000 if message.cycle_time else None
                    stream.expected_length = message.length
            stream.times.append(t)
            if message is not None:
                seen.add(message.name)
                _decode_frame(stream, message, t, bytes(frame.data))

    log.start, log.duration = first or 0.0, last or 0.0
    log.missing_messages = sorted(m.name for m in database.messages if m.name not in seen)
    return log


def _decode_frame(stream: Stream, message, t: float, data: bytes) -> None:
    if len(data) < message.length:
        stream.short_frames += 1
    try:
        values = message.decode(data, decode_choices=False, allow_truncated=True)
        raw = message.decode(data, decode_choices=False, scaling=False, allow_truncated=True) \
            if message.protocol == "j1939" else None
    except (cantools.database.DecodeError, ValueError, KeyError):
        stream.decode_errors += 1
        return
    for name, value in values.items():
        definition = message.get_signal_by_name(name)
        signal = stream.signals.get(name)
        if signal is None:
            choices = {int(k): str(v) for k, v in (definition.choices or {}).items()}
            signal = stream.signals[name] = Signal(name, definition.unit or "", definition.minimum,
                                                   definition.maximum, choices)
        if raw is not None and _j1939_unavailable(definition, raw[name]):
            value = None
        signal.times.append(t)
        signal.values.append(value)
