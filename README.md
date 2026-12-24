# Shift Gap Check

An offline shift-schedule auditor. Compare proposed shift times by employee ID,
flag overlaps, and flag short breaks between work periods before a roster is approved.
Python 3.10+, standard library only. No account, network access, or telemetry.

## Quick start

```sh
python3 shift_gap_check.py examples/schedule.csv --min-rest-hours 10
python3 shift_gap_check.py examples/schedule.csv -o report.json --fail-on-findings
```

On Windows, use `python` or `py -3`. The input CSV uses UTF-8 (BOM accepted),
with exactly three case-sensitive headers, in any order:

```csv
employee,start,end
SAMPLE-A,2027-01-05T08:00+00:00,2027-01-05T16:00+00:00
SAMPLE-A,2027-01-05T14:00+00:00,2027-01-05T19:00+00:00
SAMPLE-A,2027-01-06T02:00+00:00,2027-01-06T10:00+00:00
```

Employee IDs are case-sensitive and trimmed, preserving leading zeros. For
overnight shifts, enter the full date of the end time. Use an explicit numeric
UTC offset or `Z` in every timestamp; optional whole seconds are accepted.
The tool compares actual elapsed time in UTC rather than ambiguous wall-clock
hours. Enter correct offsets for each timestamp when clocks change; offset
selection and daylight-saving rules are the caller's responsibility.

The JSON report contains counts and the exact CSV line numbers/times/employee
IDs for each finding (multiline quoted CSV records use their ending line).
`overlap` reports the intersection of each overlapping shift pair, in seconds.
`short_rest` reports a consecutive gap shorter than the configured duration,
including zero when shifts touch. Overlapping shifts are treated as one
continuous work period when calculating rest; a nested shift end does not
create a spurious rest gap. A gap equal to the threshold is not flagged.
Different employees do not affect one another.

The default planning threshold is 10 hours. Set any 0–168-hour threshold
representable in whole seconds with `--min-rest-hours` (e.g. `7.5`); set zero
to disable short-rest findings. This is not a legal minimum or a substitute for
local employment-law review. It checks only the supplied schedule: missing
shifts can make gaps appear longer than they are. It does not check breaks
within a shift, total weekly hours, labor-law compliance, or staffing coverage.
Large schedules with many overlaps may produce a large report because each
overlapping pair is listed.

Output defaults to JSON on stdout. With `-o`, the report uses a new file and
refuses to overwrite an existing one (including the input schedule). Do not
redirect stdout to the input file; a shell could truncate it before execution.
Check failures before consuming a report.

Exit codes: 0 valid audit; 1 findings when `--fail-on-findings` is given;
2 invalid input/arguments or I/O error. A malformed input fails rather than
quietly ignoring a row. The report contains the supplied employee IDs and
schedule; keep real input/output local and redact before sharing.

## 中文说明

本地排班检查工具，按员工编号检测：

- 同一员工的班次重叠（列出具体重叠秒数与 CSV 行号）。
- 两次连续工作之间的休息间隔过短（先合并重叠班次，避免计算虚假的休息）。
- 支持跨夜和带时区偏移的时间戳；按 UTC 实际经过时间计算。

```sh
python3 shift_gap_check.py examples/schedule.csv --min-rest-hours 10 -o report.json
```

CSV 列名为 `employee,start,end`，顺序不限，示例使用虚构编号和日期。
时间必须写全日期、时间和时区偏移（如 `2027-01-05T08:00+00:00`）；
跨夜班结束日期必须准确，夏令时偏移需要由用户正确填写。
默认休息规划阈值为 10 小时，可修改为企业自行设定的阈值；它不是法律规定，
也不包含周总工时、班内休息、人员覆盖等检查。
真正的排班表可能包含个人信息，工具不联网，请勿把真实班表或报告公开。
输出路径必须不存在，不覆盖原文件。

## Tests

```sh
python3 -m unittest discover -s tests -v
```

All examples and test IDs are synthetic. CI configuration is included; actual
workflow status is available from the repository's Actions page.

MIT licensed. See [LICENSE](LICENSE).
