#!/usr/bin/env python3
"""Audit scheduling overlaps and short intervals between shifts, offline."""

from __future__ import annotations

import argparse
import csv
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
import json
from pathlib import Path
import re
import sys

VERSION = "0.1.0"
FIELDS = {"employee", "start", "end"}
# Require explicit numeric UTC offset or Z; no ambiguous naive local timestamps.
ISO = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2})?(?:Z|[+-]\d{2}:\d{2})\Z")


class ScheduleError(ValueError):
    """Malformed shift input."""


@dataclass(frozen=True)
class Shift:
    employee: str
    start: datetime
    end: datetime
    line: int

    @property
    def start_utc(self):
        return self.start.astimezone(timezone.utc)

    @property
    def end_utc(self):
        return self.end.astimezone(timezone.utc)


def timestamp(text: str) -> datetime:
    text = text.strip()
    if not ISO.fullmatch(text):
        raise ScheduleError("timestamp must be YYYY-MM-DDTHH:MM[:SS] with Z or ±HH:MM")
    try:
        if text[-1] == "Z":
            text = text[:-1] + "+00:00"
        # fromisoformat normalizes some out-of-range offset minutes: reject first.
        offset = text[-6:]
        if int(offset[1:3]) > 23 or int(offset[4:]) > 59:
            raise ValueError
        return datetime.fromisoformat(text)
    except ValueError as exc:
        raise ScheduleError("invalid date, time, or UTC offset") from exc


def read_shifts(path: Path) -> list[Shift]:
    result = []
    try:
        with path.open(encoding="utf-8-sig", newline="") as stream:
            reader = csv.DictReader(stream, strict=True)
            if reader.fieldnames is None or len(reader.fieldnames) != 3 or set(reader.fieldnames) != FIELDS:
                raise ScheduleError("expected exactly employee,start,end columns in any order")
            for record in reader:
                line = reader.line_num
                try:
                    if None in record or any(record[key] is None for key in FIELDS):
                        raise ScheduleError("wrong number of columns")
                    employee = record["employee"].strip()
                    if not employee or any(ord(ch) < 32 or 127 <= ord(ch) <= 159 for ch in employee):
                        raise ScheduleError("employee ID must be nonempty single-line text")
                    start = timestamp(record["start"])
                    end = timestamp(record["end"])
                    shift = Shift(employee, start, end, line)
                    # UTC avoids local wall-clock comparisons across offset changes.
                    if shift.end_utc <= shift.start_utc:
                        raise ScheduleError("end must be after start")
                    result.append(shift)
                except (ScheduleError, OverflowError) as exc:
                    raise ScheduleError(f"row {line}: {exc}") from exc
    except (UnicodeError, csv.Error) as exc:
        raise ScheduleError("invalid UTF-8 CSV") from exc
    return result


def rest_threshold(value: str) -> timedelta:
    """Hours, exact to whole seconds; reject NaN/negative/unreasonable values."""
    try:
        if not re.fullmatch(r"[0-9]{1,3}(?:\.[0-9]{1,12})?", value):
            raise ValueError
        hours = Decimal(value)
        if not hours.is_finite() or not 0 <= hours <= 168:
            raise ValueError
        seconds = hours * 3600
        if seconds != seconds.to_integral_value():
            raise ValueError
        return timedelta(seconds=int(seconds))
    except (InvalidOperation, ValueError, OverflowError) as exc:
        raise argparse.ArgumentTypeError("min rest must be 0–168 hours, exact to whole seconds") from exc


def summary(first: Shift, second: Shift, kind: str, duration: timedelta) -> dict:
    return {
        "kind": kind,
        "employee": first.employee,
        "first_line": first.line,
        "first_start": first.start.isoformat(),
        "first_end": first.end.isoformat(),
        "second_line": second.line,
        "second_start": second.start.isoformat(),
        "second_end": second.end.isoformat(),
        # Timestamp format limited to whole seconds; preserve exact duration.
        "seconds": int(duration.total_seconds()),
    }


def audit(shifts: list[Shift], min_rest: timedelta) -> dict:
    """Detect every overlapping shift pair and short rest between work blocks."""
    by_employee: dict[str, list[Shift]] = {}
    for shift in shifts:
        by_employee.setdefault(shift.employee, []).append(shift)

    findings = []
    for employee, rows in sorted(by_employee.items()):
        ordered = sorted(rows, key=lambda shift: (shift.start_utc, shift.end_utc, shift.line))
        active: list[Shift] = []
        boundary: Shift | None = None
        for current in ordered:
            # Half-open intervals: touching endpoints are allowed, rest may be 0.
            active = [previous for previous in active if previous.end_utc > current.start_utc]
            for previous in active:
                overlap = min(previous.end_utc, current.end_utc) - current.start_utc
                findings.append(summary(previous, current, "overlap", overlap))
            active.append(current)

            # Consider rest between unioned work periods, not nested shift ends.
            if boundary is None:
                boundary = current
            elif current.start_utc >= boundary.end_utc:
                gap = current.start_utc - boundary.end_utc
                if gap < min_rest:
                    findings.append(summary(boundary, current, "short_rest", gap))
                boundary = current
            elif current.end_utc > boundary.end_utc:
                boundary = current

    return {
        "version": VERSION,
        "min_rest_seconds": int(min_rest.total_seconds()),
        "shift_count": len(shifts),
        "worker_count": len(by_employee),
        "overlap_count": sum(f["kind"] == "overlap" for f in findings),
        "short_rest_count": sum(f["kind"] == "short_rest" for f in findings),
        "findings": findings,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description="Audit shift overlaps and rest gaps using local CSV.")
    parser.add_argument("--version", action="version", version=VERSION)
    parser.add_argument("schedule", type=Path, help="UTF-8 CSV with employee,start,end")
    parser.add_argument("--min-rest-hours", type=rest_threshold, default=timedelta(hours=10),
                        help="planning threshold in hours (default 10; not a legal minimum)")
    parser.add_argument("-o", "--output", type=Path, help="new JSON report file; default stdout")
    parser.add_argument("--fail-on-findings", action="store_true", help="exit 1 if findings exist")
    args = parser.parse_args(argv)
    try:
        result = audit(read_shifts(args.schedule), args.min_rest_hours)
        rendered = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
        if args.output is None:
            sys.stdout.reconfigure(encoding="utf-8")
            sys.stdout.write(rendered)
        else:
            # Exclusive creation protects existing report and original CSV.
            with args.output.open("x", encoding="utf-8", newline="\n") as stream:
                stream.write(rendered)
        return int(bool(result["findings"]) and args.fail_on_findings)
    except (ScheduleError, OSError, UnicodeError, OverflowError) as exc:
        # Error details supplied for malformed rows, but never private input content.
        if isinstance(exc, ScheduleError):
            print(f"shift-gap-check: {exc}", file=sys.stderr)
        elif isinstance(exc, FileExistsError):
            print("shift-gap-check: output already exists", file=sys.stderr)
        else:
            print("shift-gap-check: could not read/write schedule or report", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
