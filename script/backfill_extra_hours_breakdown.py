#!/usr/bin/env python
"""
Put the invoiced per-day extra-hours lines onto memos, so the invoice can show
the breakdown under "Extra Charges - <month>".

WHY THIS EXISTS
    A manually entered memo stores the charge that was typed in, but the day
    rows under it are recalculated from attendance. Where the two disagree -
    a package whose end time falls inside a rate slot, or incomplete
    attendance - the invoice hides the rows (see _reconciled_day_rows in
    core/views.py) and the parent sees only a total. This script writes the
    day lines that were actually invoiced, taken from the billing workbook, so
    the breakdown reconciles and is shown.

WHAT IT CHANGES
    Only calculation_details["extra_hours_breakdown"] on the PREVIOUS-month
    detail row. No charge, balance or total is touched: a memo is skipped
    unless the day lines add up to the extra-hours charge already stored on it.

INPUT
    A JSON file of day lines keyed by admission number:
        {"D218": {"total": 3625.0,
                  "days": [{"date": "2026-10-02", "time_out": "19:04",
                            "charges": 825.0}, ...]}}

SAFETY
    * Dry-run by default - prints what it would change and writes nothing.
    * Pass --apply to write.
    * Re-running is safe: a memo already holding the right lines is left alone.

USAGE (inside the web/app container):
    docker exec <web-container> python /app/script/backfill_extra_hours_breakdown.py \
        /tmp/extra_days.json --month 11 --year 2026            # dry-run
    docker exec <web-container> python /app/script/backfill_extra_hours_breakdown.py \
        /tmp/extra_days.json --month 11 --year 2026 --apply    # execute
"""

import argparse
import difflib
import json
import os
import re
import sys

import django

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "daycareSystem.settings")
django.setup()

from django.db import transaction  # noqa: E402

from core.models import InvoiceMemoDetail  # noqa: E402


def parse_args():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("day_lines", help="JSON file of day lines, keyed by admission number")
    p.add_argument("--month", type=int, required=True, help="memo month, e.g. 11")
    p.add_argument("--year", type=int, required=True, help="memo year, e.g. 2026")
    p.add_argument("--apply", action="store_true", help="write the changes")
    p.add_argument("--user", default="breakdown-backfill", help="value for user_updated")
    return p.parse_args()


def adm_key(admission_number):
    """D0218 and D218 are the same child."""
    digits = re.sub(r"[^0-9]", "", admission_number or "")
    return f"D{int(digits)}" if digits else None


def names_agree(child, sheet_name):
    """
    Does this workbook sheet really belong to this child?

    Excel cuts a tab name at 31 characters, which can shorten an admission
    number into a different child's ("... Edirisooriya D611" -> "D6"), and the
    amounts can coincide, so the admission number alone is not proof. Spelling
    varies between the workbook and the register (Ositha/Oshitha,
    Duyana/Dyuyana), so compare loosely and let a human see anything doubtful.
    """
    if not sheet_name:
        return False
    full = f"{child.child_first_name or ''} {child.child_last_name or ''}"
    ours = {w for w in re.findall(r"[a-z]{3,}", full.lower())}
    theirs = {w for w in re.findall(r"[a-z]{3,}", sheet_name.lower())}
    if ours & theirs:
        return True
    # No word in common: allow a near-miss spelling of any single name part.
    for a in ours:
        for b in theirs:
            if difflib.SequenceMatcher(None, a, b).ratio() >= 0.75:
                return True
    return False


def main():
    args = parse_args()
    with open(args.day_lines, encoding="utf-8") as f:
        source = json.load(f)

    print("MODE:", "APPLY (changes WILL be committed)" if args.apply else "DRY-RUN (no changes)")
    print(f"memos: {args.month:02d}/{args.year}   day-line records: {len(source)}\n")

    details = (InvoiceMemoDetail.objects
               .filter(memo__memo_month=args.month, memo__memo_year=args.year,
                       month_type="PREVIOUS")
               .select_related("memo", "memo__child"))

    updated = already = no_source = mismatched = no_charge = wrong_child = 0
    with transaction.atomic():
        for detail in details.order_by("memo__memo_code"):
            child = detail.memo.child
            key = adm_key(child.admission_number)
            charge = float(detail.extra_hours_charge or 0)
            entry = source.get(key)
            label = f"{detail.memo.memo_code} {child.admission_number:<6}"

            if charge == 0:
                no_charge += 1
                continue
            if not entry:
                no_source += 1
                print(f"  {label} no day lines in the workbook for a charge of {charge:,.2f}")
                continue
            if abs(float(entry["total"]) - charge) > 0.01:
                mismatched += 1
                print(f"  {label} workbook {float(entry['total']):,.2f} != memo {charge:,.2f} - left alone")
                continue
            sheet_name = entry.get("name") or entry.get("sheet") or ""
            if not names_agree(child, sheet_name):
                wrong_child += 1
                print(f"  {label} {child.child_first_name} {child.child_last_name}"
                      f" does NOT match sheet {sheet_name!r} - left alone")
                continue

            stored = (detail.calculation_details or {}).get("extra_hours_breakdown") or []
            stored_total = round(sum(float(r.get("charges") or 0) for r in stored), 2)
            if len(stored) == len(entry["days"]) and abs(stored_total - charge) <= 0.01:
                already += 1
                continue

            rows = [
                {
                    "date": d["date"],
                    "time_out": d.get("time_out", ""),
                    "charges": float(d["charges"]),
                    "extra_hours_display": "",
                    "source": "invoice workbook",
                }
                for d in entry["days"]
            ]
            updated += 1
            print(f"  {label} {len(stored)} stored row(s) ({stored_total:,.2f})"
                  f" -> {len(rows)} invoiced row(s) ({charge:,.2f})")
            if args.apply:
                cd = dict(detail.calculation_details or {})
                cd["extra_hours_breakdown"] = rows
                cd["extra_hours_breakdown_source"] = "invoice workbook"
                detail.calculation_details = cd
                detail.user_updated = args.user
                detail.save(update_fields=["calculation_details", "user_updated", "date_updated"])

        if not args.apply:
            transaction.set_rollback(True)

    print(f"\n  to update          : {updated}")
    print(f"  already correct    : {already}")
    print(f"  no workbook lines  : {no_source}")
    print(f"  totals disagree    : {mismatched}")
    print(f"  name does not match: {wrong_child}")
    print(f"  no extra-hours fee : {no_charge}")
    if not args.apply:
        print("\nDRY-RUN complete. Re-run with --apply to write.")
    else:
        print("\nDONE. No charges or totals were changed.")


if __name__ == "__main__":
    main()
