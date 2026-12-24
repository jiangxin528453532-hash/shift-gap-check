import argparse
from datetime import timedelta
import json
import subprocess
import sys
import tempfile
from pathlib import Path
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from shift_gap_check import Shift, ScheduleError, audit, read_shifts, rest_threshold, timestamp

SCRIPT = Path(__file__).resolve().parent.parent / "shift_gap_check.py"


def shift(emp, start, end, line):
    return Shift(emp, timestamp(start), timestamp(end), line)


def invoke(*args):
    return subprocess.run([sys.executable, str(SCRIPT), *map(str, args)],
                          text=True, encoding="utf-8", capture_output=True)


class AuditTests(unittest.TestCase):
    def test_touching_zero_rest(self):
        shifts = [
            shift("A", "2027-01-05T08:00Z", "2027-01-05T12:00Z", 2),
            shift("A", "2027-01-05T12:00Z", "2027-01-05T16:00Z", 3),
        ]
        r = audit(shifts, timedelta(hours=10))
        self.assertEqual(r["overlap_count"], 0)
        self.assertEqual(r["short_rest_count"], 1)
        self.assertEqual(r["findings"][0]["seconds"], 0)
        self.assertEqual(audit(shifts, timedelta(0))["findings"], [])

    def test_nested_overlaps_and_merged_rest_boundary(self):
        # A nested end is not the actual end of the work period.
        shifts = [
            shift("A", "2027-01-05T08:00Z", "2027-01-05T18:00Z", 2),
            shift("A", "2027-01-05T09:00Z", "2027-01-05T10:00Z", 3),
            shift("A", "2027-01-06T02:00Z", "2027-01-06T10:00Z", 4),
        ]
        r = audit(shifts, timedelta(hours=10))
        self.assertEqual(r["overlap_count"], 1)
        self.assertEqual(r["short_rest_count"], 1)
        self.assertEqual(r["findings"][0]["seconds"], 3600)
        self.assertEqual(r["findings"][1]["first_line"], 2)
        self.assertEqual(r["findings"][1]["seconds"], 8 * 3600)

    def test_transitive_overlap_union(self):
        rows = [
            shift("A", "2027-01-05T08:00Z", "2027-01-05T12:00Z", 2),
            shift("A", "2027-01-05T11:00Z", "2027-01-05T16:00Z", 3),
            shift("A", "2027-01-05T15:00Z", "2027-01-05T18:00Z", 4),
            shift("A", "2027-01-06T00:00Z", "2027-01-06T01:00Z", 5),
        ]
        r = audit(rows, timedelta(hours=7))
        self.assertEqual(r["overlap_count"], 2)
        self.assertEqual(r["short_rest_count"], 1)
        self.assertEqual(r["findings"][-1]["seconds"], 21600)
        self.assertEqual(r["findings"][-1]["first_line"], 4)

    def test_distinct_people_and_exact_threshold(self):
        rows = [
            shift("B", "2027-01-05T09:00Z", "2027-01-05T10:00Z", 2),
            shift("A", "2027-01-05T08:00Z", "2027-01-05T12:00Z", 3),
            shift("A", "2027-01-05T22:00Z", "2027-01-06T02:00Z", 4),
        ]
        r = audit(rows, timedelta(hours=10))
        self.assertEqual(r["worker_count"], 2)
        self.assertEqual(r["findings"], [])

    def test_offsets_actual_elapsed(self):
        # Clocks shift forward; only five real hours pass, not six.
        rows = [
            shift("A", "2027-03-27T19:00+01:00", "2027-03-28T00:00+01:00", 2),
            shift("A", "2027-03-28T06:00+02:00", "2027-03-28T12:00+02:00", 3),
        ]
        r = audit(rows, timedelta(hours=6))
        self.assertEqual(r["short_rest_count"], 1)
        self.assertEqual(r["findings"][0]["seconds"], 18000)

    def test_same_start_each_pair_flagged(self):
        rows = [shift("A", "2027-01-05T08:00Z", "2027-01-05T12:00Z", line)
                for line in (2, 3, 4)]
        self.assertEqual(audit(rows, timedelta(hours=10))["overlap_count"], 3)

    def test_actual_time_overlap_with_different_offsets(self):
        rows = [
            shift("A", "2027-01-05T08:00+02:00", "2027-01-05T12:00+02:00", 2),
            shift("A", "2027-01-05T09:00Z", "2027-01-05T12:00Z", 3),
        ]
        self.assertEqual(audit(rows, timedelta(0))["findings"][0]["seconds"], 3600)

    def test_empty(self):
        self.assertEqual(audit([], timedelta(hours=10))["shift_count"], 0)

    def test_invalid_timestamp_and_threshold(self):
        for value in ("2027-01-05T08:00", "2027-02-30T09:00Z", "2027-01-01T00:00+01:60",
                      "2027-01-01T00:00+24:00", "2027-01-01 00:00:00Z"):
            with self.subTest(value=value), self.assertRaises(ScheduleError):
                timestamp(value)
        for value in ("nan", "inf", "-1", "169", "0.0001"):
            with self.subTest(value=value), self.assertRaises(argparse.ArgumentTypeError):
                rest_threshold(value)
        self.assertEqual(rest_threshold("7.5"), timedelta(hours=7, minutes=30))


class FileAndCLITests(unittest.TestCase):
    def test_csv_bom_and_reordered_header(self):
        with tempfile.TemporaryDirectory() as directory:
            p = Path(directory) / "schedule.csv"
            p.write_text("end,employee,start\n2027-01-05T12:00Z, 0001 ,2027-01-05T08:00Z\n",
                         encoding="utf-8-sig")
            self.assertEqual(read_shifts(p)[0].employee, "0001")

    def test_bad_rows_do_not_create_output(self):
        with tempfile.TemporaryDirectory() as directory:
            p = Path(directory) / "schedule.csv"
            out = Path(directory) / "report.json"
            for content in (
                "employee,start,end\nA,2027-01-05T10:00Z,2027-01-05T09:00Z\n",
                "employee,start,end\n,2027-01-05T10:00Z,2027-01-05T11:00Z\n",
                "employee,start,end\nA,2027-01-05T10:00Z\n",
                "worker,start,end\nA,2027-01-05T10:00Z,2027-01-05T11:00Z\n",
                "employee,start,end\nA,2027-01-05T10:00Z,2027-01-05T11:00Z,extra\n",
                "employee,start,end\nA,2027-01-05T10:00Z,2027-01-05T10:00Z\n",
            ):
                with self.subTest(content=content):
                    p.write_text(content)
                    result = invoke(p, "-o", out)
                    self.assertEqual(result.returncode, 2)
                    self.assertFalse(out.exists())

    def test_cli_example_and_exit_codes(self):
        path = SCRIPT.parent / "examples" / "schedule.csv"
        proc = invoke(path)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = json.loads(proc.stdout)
        self.assertEqual(data["overlap_count"], 1)
        self.assertEqual(data["short_rest_count"], 1)
        self.assertEqual(data["shift_count"], 4)
        self.assertEqual(invoke(path, "--fail-on-findings").returncode, 1)
        self.assertEqual(invoke(path, "--min-rest-hours", "-1").returncode, 2)

    def test_cli_refuses_existing_output(self):
        path = SCRIPT.parent / "examples" / "schedule.csv"
        original = path.read_bytes()
        self.assertEqual(invoke(path, "-o", path).returncode, 2)
        self.assertEqual(path.read_bytes(), original)

    def test_valid_file_report(self):
        path = SCRIPT.parent / "examples" / "schedule.csv"
        with tempfile.TemporaryDirectory() as directory:
            new_report = Path(directory) / "report.json"
            proc = invoke(path, "-o", new_report)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertEqual(json.loads(new_report.read_text())["overlap_count"], 1)
            self.assertEqual(proc.stdout, "")


if __name__ == "__main__":
    unittest.main()
