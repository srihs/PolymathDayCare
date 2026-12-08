#!/usr/bin/env python
"""
Pull the per-day extra-hours lines out of the monthly billing workbook, ready
for backfill_extra_hours_breakdown.py to put them on the memos.

Each child sheet lists the previous month's extra-hours days under
"Extra Charges - <month>" (date, checkout time, amount) with the total on the
last line. This reads those rows and writes:

    {"D218": {"total": 3625.0,
              "days": [{"date": "2026-10-02", "time_out": "19:04",
                        "charges": 825.0}, ...],
              "sheet": "Ositha Ranudhaya D218"}}

Only sheets whose day lines add up to their own printed total are included, so
nothing that disagrees with itself can reach a memo. Skipped sheets are listed.

Dates in the workbook are written d/m/yyyy but Excel stored the ones with a day
of 12 or less as m/d/yyyy; those are put back the right way round.

Requires openpyxl (not a project dependency - run this where the workbook is,
not on the server):

    pip install openpyxl
    python script/extract_extra_hours_from_workbook.py "Daycare invoice -Month of November 2026.xlsx" extra_days.json
"""

import datetime as dt
import json
import re
import sys

import openpyxl

if len(sys.argv) < 3:
    sys.exit(f"usage: {sys.argv[0]} <workbook.xlsx> <out.json> [extra-month] [year]")

PATH, OUT = sys.argv[1], sys.argv[2]
# The month the extra charges belong to (the month before the invoice month).
EXTRA_MONTH = int(sys.argv[3]) if len(sys.argv) > 3 else 10
YEAR = int(sys.argv[4]) if len(sys.argv) > 4 else 2026
MONTH_NAME = [
    "", "january", "february", "march", "april", "may", "june",
    "july", "august", "september", "october", "november", "december",
][EXTRA_MONTH]


def norm(v):
    return " ".join(str(v).split()).lower() if v is not None else ""


def num(v):
    if isinstance(v, bool) or v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v)
    try:
        return float(str(v).replace(",", "").strip())
    except ValueError:
        return None


def day_date(v):
    """Excel read D/M/Y as M/D/Y when the day was <= 12; put it back."""
    if isinstance(v, dt.datetime):
        if v.month == EXTRA_MONTH:
            return v.date().isoformat()
        if v.day == 10:  # Excel's 'day' is really our month position
            try:
                return dt.date(YEAR, EXTRA_MONTH, v.month).isoformat()
            except ValueError:
                return None
        return None
    m = re.match(r"^(\d{1,2})[/.-](\d{1,2})[/.-](\d{2,4})$", str(v).strip())
    if not m:
        return None
    d, mo, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
    y = y if y > 100 else 2000 + y
    if y != YEAR or mo != EXTRA_MONTH:
        return None
    try:
        return dt.date(y, mo, d).isoformat()
    except ValueError:
        return None


def day_time(v):
    if isinstance(v, (dt.time, dt.datetime)):
        return v.strftime("%H:%M")
    n = num(v)
    if n is None:
        return ""
    hh, mm = int(n), int(round((n - int(n)) * 100))
    return f"{hh:02d}:{mm:02d}" if 0 <= hh < 24 and 0 <= mm < 60 else ""


def sheet_name_cell(ws):
    """The 'Name' value printed on the invoice - the full, untruncated name."""
    for row in ws.iter_rows(max_row=14):
        for c in row:
            if isinstance(c.value, str) and c.value.strip().lower() == "name":
                for cc in range(c.column + 1, c.column + 6):
                    v = ws.cell(row=c.row, column=cc).value
                    if v is not None and str(v).strip():
                        return str(v).strip()
    return ""


wb = openpyxl.load_workbook(PATH, data_only=True)
out, skipped = {}, []

for tab in wb.sheetnames:
    ws = wb[tab]
    if tab == "Example":
        continue
    # Excel truncates a tab name at 31 characters, which can cut an admission
    # number short ("... Edirisooriya D611" -> "... Edirisooriya D6") and point
    # at a different real child. The Name cell inside the sheet is not cut, so
    # prefer it, and carry both plus the name so the backfill can check.
    tab_adm = re.search(r"\bD\s?0*(\d{1,4})\b", tab)
    name_cell = sheet_name_cell(ws)
    cell_adm = re.search(r"\(?\bD\s?0*(\d{1,4})\)?", name_cell or "")
    adm = cell_adm or tab_adm
    if not adm:
        continue
    labels, amount_cols = {}, []
    for row in ws.iter_rows():
        for c in row:
            if isinstance(c.value, str) and norm(c.value):
                t = norm(c.value)
                labels.setdefault(t, []).append((c.row, c.column))
                if t == "amount":
                    amount_cols.append((c.row, c.column))
    pos = next(
        (p[0] for t, p in labels.items() if t.startswith(f"extra charges - {MONTH_NAME}")),
        None,
    )
    if not pos:
        continue
    er, ec = pos
    acol = next((c for (r, c) in sorted(amount_cols) if r <= er), ec + 4)
    printed = num(ws.cell(row=er, column=acol).value)

    days = []
    ok = True
    for r in range(er + 1, min(er + 40, ws.max_row + 1)):
        dv = ws.cell(row=r, column=ec + 1).value
        tv = ws.cell(row=r, column=ec + 2).value
        av = num(ws.cell(row=r, column=acol - 1).value)
        tot = num(ws.cell(row=r, column=acol).value)
        if dv is None and av is None:
            if days:
                break
            continue
        if dv is None:
            break
        iso = day_date(dv)
        if iso is None or av is None:
            ok = False
            break
        days.append({"date": iso, "time_out": day_time(tv), "charges": av})
        if tot is not None:
            printed = tot

    total = round(sum(d["charges"] for d in days), 2)
    key = f"D{int(adm.group(1))}"
    if not days or not ok:
        if printed:
            skipped.append(f"{tab}: printed {printed} but day lines unreadable/absent")
        continue
    if printed is not None and abs(total - printed) > 0.01:
        skipped.append(f"{tab}: day lines {total} != printed {printed}")
        continue
    if key in out and out[key]["total"] != total:
        skipped.append(f"{tab}: duplicate sheet for {key} with a different total")
    out[key] = {
        "total": total,
        "days": days,
        "sheet": tab,
        "name": name_cell or tab,  # checked against the child before writing
    }

with open(OUT, "w", encoding="utf-8") as f:
    json.dump(out, f, indent=1)

truncated = [
    f"{v['sheet']!r} -> {k} (from the Name cell {v['name']!r})"
    for k, v in out.items()
    if len(v["sheet"]) >= 30 and k[1:] not in v["sheet"]
]
if truncated:
    print("tab names cut short by Excel; admission number taken from the Name cell:")
    for t in truncated:
        print("   ", t)

print(f"sheets with usable {MONTH_NAME.capitalize()} day lines: {len(out)}")
print(f"sum of their extra charges: Rs {sum(v['total'] for v in out.values()):,.2f}")
print(f"skipped: {len(skipped)}")
for s in skipped[:12]:
    print("   ", s)
