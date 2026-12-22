from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .analyze import find_problems
from .decode import decode_log
from .export import write_samples, write_table
from .report import write_report


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="canreport", description="Decode a CAN log with a DBC file.")
    p.add_argument("log", type=Path, help="log file: .blf .asc .trc .mf4 .log .csv")
    p.add_argument("dbc", type=Path, help="DBC file")
    p.add_argument("-o", "--out", type=Path, default=Path("output"), help="output folder (default: output)")
    p.add_argument("-b", "--bitrate", type=int, default=500_000, help="bus speed in bit/s (default: 500000)")
    p.add_argument("--step", type=float, default=0.1, help="time step of the table CSV in s (default: 0.1)")
    args = p.parse_args(argv)

    if args.bitrate <= 0 or args.step <= 0:
        p.error("--bitrate and --step must be greater than 0")
    for path in (args.log, args.dbc):
        if not path.is_file():
            p.error(f"file not found: {path}")
    try:
        log = decode_log(args.log, args.dbc)
    except Exception as error:  # the log and DBC parsers raise many different types
        print(f"Cannot read the input: {error}", file=sys.stderr)
        return 1
    if not log.frames:
        print("The log has no frames.", file=sys.stderr)
        return 1

    args.out.mkdir(parents=True, exist_ok=True)
    stem = args.log.stem
    samples = write_samples(log, args.out / f"{stem}_samples.csv")
    write_table(log, args.out / f"{stem}_table.csv", args.step)
    problems = find_problems(log, args.bitrate)
    write_report(log, problems, args.bitrate, args.out / f"{stem}_report.html")

    print(f"{log.frames} frames, {log.duration:.1f} s, {samples} signal samples")
    for item in problems:
        print(f"  [{item.level}] {item.title}. {item.detail}")
    print(f"Files are in {args.out.resolve()}")
    return 0
