"""
Two agreed corrections to October 2026 billing.

A. Short overruns not charged (D219, D0433)
   Days a few minutes past the package end time were left off the invoice,
   so the stored day lines did not add up to the charge and the invoice
   printed the total with no breakdown. Raise the October extra-hours
   charge to what the attendance calculation gives, and store the lines.

B. A stale package mapping (D309)
   The mapping said "Up to 5.30" (ends 17:40) while the billing treated the
   child as "Up to 6.30": the memo charges the 6.30 package fee, and the
   October extra-hours amount is exactly the days past 18:30. The mapping is
   superseded from 1 Oct 2026 the same way the package-mapping screen does
   it - the old row is closed the day before and deactivated - so earlier
   months keep billing on the old package. With the mapping right, the
   calculation reproduces the invoiced amount exactly.

Both corrections make the day lines agree with the charge, which is what
build_memo_invoice requires before it will print a breakdown.

Usage:
    docker exec <web-container> python /app/script/fix_october_2026_billing.py
    docker exec <web-container> python /app/script/fix_october_2026_billing.py --apply
"""

import datetime
import os
import re
import sys
from decimal import Decimal

import django

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "daycareSystem.settings")
django.setup()

from django.db import transaction  # noqa: E402

from core import views  # noqa: E402
from core.models import (  # noqa: E402
    Child,
    ChildPackageMapping,
    FixedPackage,
    InvoiceMemoDetail,
)

APPLY = "--apply" in sys.argv
USER = "oct-2026-billing-fix"

MONTH, YEAR = 10, 2026           # the month being corrected
MEMO_MONTH, MEMO_YEAR = 11, 2026  # the memo that carries it as PREVIOUS

OVERRUN = ["D219", "D0433"]       # correction A
STALE_MAPPING = "D309"            # correction B
NEW_PACKAGE_CODE = "FIP003"       # "Up to 6.30"
CHANGE_FROM = datetime.date(2026, 10, 1)


def adm_key(admission_number):
    """D0219 and D219 are the same child."""
    digits = re.sub(r"[^0-9]", "", admission_number or "")
    return f"D{int(digits)}" if digits else None


def find_child(admission_number):
    want = adm_key(admission_number)
    hits = [c for c in Child.objects.all() if adm_key(c.admission_number) == want]
    if len(hits) != 1:
        sys.exit(f"{admission_number}: expected one child, found {len(hits)}")
    return hits[0]


def calculated(child):
    data = views.fetch_detailed_charges_breakdown(child.id, MONTH, YEAR)
    rows = (data or {}).get("extra_hours", {}).get("breakdown", []) or []
    return rows, round(sum(float(r.get("charges") or 0) for r in rows), 2)


def previous_detail(child):
    detail = (InvoiceMemoDetail.objects
              .filter(memo__child=child, memo__memo_month=MEMO_MONTH,
                      memo__memo_year=MEMO_YEAR, month_type="PREVIOUS")
              .select_related("memo").first())
    if not detail:
        sys.exit(f"{child.admission_number}: no {MEMO_MONTH:02d}/{MEMO_YEAR} memo")
    return detail


def supersede_mapping(old, package):
    """Close the old mapping and open a new one, as the mapping screen does."""
    old.effective_to = CHANGE_FROM - datetime.timedelta(days=1)
    old.is_active = False
    old.user_updated = USER
    old.save()
    return ChildPackageMapping.objects.create(
        child=old.child,
        normal_package=package,
        holiday_package=old.holiday_package,
        vacation_package=old.vacation_package,
        discount=old.discount,
        is_holiday_package=old.is_holiday_package,
        effective_from=CHANGE_FROM,
        effective_to=None,
        user_created=USER,
        is_active=True,
    )


def store(detail, rows, charge):
    """Write the charge and its day lines, then roll the totals up."""
    detail.extra_hours_charge = Decimal(str(charge))
    details = dict(detail.calculation_details or {})
    details["extra_hours_breakdown"] = rows
    detail.calculation_details = details
    detail.user_updated = USER
    detail.calculate_totals()
    detail.save()
    detail.memo.calculate_totals()


def main():
    print("APPLY" if APPLY else "DRY RUN - no changes will be kept")
    print()

    with transaction.atomic():
        # B first, so that A and B both read a correct package end time.
        child = find_child(STALE_MAPPING)
        package = FixedPackage.objects.get(package_code=NEW_PACKAGE_CODE, is_active=True)
        old = (ChildPackageMapping.objects.filter(child=child)
               .order_by("-effective_from").first())
        if not old:
            sys.exit(f"{child.admission_number}: no package mapping to supersede")

        print("=" * 72)
        print(f"B. {child.admission_number} {child.child_first_name} "
              f"{child.child_last_name} - package mapping")

        in_force = views.get_package_mapping_for_period(child, MONTH, YEAR)
        already = (in_force and in_force.normal_package
                   and in_force.normal_package.package_code == NEW_PACKAGE_CODE)
        if already:
            print(f"   already on {NEW_PACKAGE_CODE} for {MONTH:02d}/{YEAR} "
                  f"(mapping from {in_force.effective_from}) - leaving it alone")
        else:
            print(f"   was {old.normal_package.package_code} "
                  f"({old.normal_package.to_time:%H:%M}) "
                  f"{old.effective_from} .. {old.effective_to or 'open'}")
            print(f"   now {package.package_code} ({package.to_time:%H:%M}) "
                  f"from {CHANGE_FROM}, open-ended")
            supersede_mapping(old, package)

        for month, label in [(9, "September"), (10, "October"), (11, "November")]:
            got = views.get_package_mapping_for_period(child, month, YEAR)
            normal = got.normal_package if got else None
            print(f"   {label:10} bills on "
                  f"{normal.package_code + ' ' + normal.to_time.strftime('%H:%M')}"
                  if normal else f"   {label:10} has no mapping")

        for admission_number in OVERRUN + [STALE_MAPPING]:
            child = find_child(admission_number)
            detail = previous_detail(child)
            rows, total = calculated(child)
            stored = detail.calculation_details.get("extra_hours_breakdown") or []
            print("=" * 72)
            print(f"{child.admission_number} {child.child_first_name} "
                  f"{child.child_last_name} - {detail.memo.memo_code}")
            print(f"   charge {detail.extra_hours_charge} -> {total:.2f}, "
                  f"{len(stored)} stored line(s) -> {len(rows)}")
            for row in rows:
                print(f"      {row['date']} out {row['time_out']} "
                      f"({row['extra_hours_display']}) {row['charges']:.0f}")
            was_due = detail.memo.net_amount_due
            store(detail, rows, total)
            detail.memo.refresh_from_db()
            print(f"   memo net amount due {was_due} -> {detail.memo.net_amount_due}")

        if not APPLY:
            print("\nDRY RUN - rolled back. Re-run with --apply to keep the changes.")
            transaction.set_rollback(True)
        else:
            print("\nAPPLIED")


if __name__ == "__main__":
    main()
