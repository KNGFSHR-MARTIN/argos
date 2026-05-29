"""Import a rating guide workbook into a versioned RateSet.

Usage:
    python manage.py import_rate_card "SP Rating Guide v50 ....xlsx" --version v50 --activate

Re-runnable: re-importing the same version replaces that RateSet's factors.
The workbook is treated as the source of truth; the spreadsheet's column order
(Dog Bronze..Premier Plus, then Cat Bronze..Premier Plus) is assumed stable.
"""

from __future__ import annotations

import os
import re
from decimal import Decimal

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from products import constants as pc
from products.models import CoverLevel
from rating.models import RateFactor, RateSet

# Ordered (animal, cover_code) slots matching the 12 data columns of every tab.
COVER_SLOTS = (
    [("dog", c["code"]) for c in pc.COVER_LEVELS]
    + [("cat", c["code"]) for c in pc.COVER_LEVELS]
)
DOG_SLOTS = [("dog", c["code"]) for c in pc.COVER_LEVELS]
CAT_SLOTS = [("cat", c["code"]) for c in pc.COVER_LEVELS]


def _is_decline(v) -> bool:
    return isinstance(v, str) and v.strip().lower().startswith("decline")


def _to_decimal(v) -> Decimal | None:
    if v is None or v == "":
        return None
    if isinstance(v, str):
        v = v.replace(",", "").strip()
        if not v:
            return None
    return Decimal(str(v))


def _numbers(label) -> list[float]:
    """Pull all numbers out of a band label (commas stripped)."""
    s = str(label).replace(",", "")
    return [float(x) for x in re.findall(r"\d+(?:\.\d+)?", s)]


def _parse_band(label):
    """Return (band_min, band_max) from a band label.

    Handles '5', '24–28', '241+', '90 and over', '£601–£1,200', '0 - 19.999'.
    """
    s = str(label)
    nums = _numbers(s)
    if not nums:
        return None
    open_ended = "+" in s or "over" in s.lower()
    if open_ended:
        return (nums[0], None)
    if len(nums) >= 2:
        return (nums[0], nums[1])
    return (nums[0], nums[0])


class Command(BaseCommand):
    help = "Import a rating guide .xlsx into a versioned RateSet."

    def add_arguments(self, parser):
        parser.add_argument("path")
        parser.add_argument("--rate-version", dest="rate_version", required=True)
        parser.add_argument("--activate", action="store_true",
                             help="Make this the sole active RateSet after import.")

    def handle(self, *args, **opts):
        try:
            import openpyxl
        except ImportError as exc:
            raise CommandError("openpyxl is required: pip install openpyxl") from exc

        path = opts["path"]
        if not os.path.exists(path):
            raise CommandError(f"File not found: {path}")

        wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
        self._ensure_cover_levels()

        scheme, eff_date = self._read_meta(wb)

        with transaction.atomic():
            rate_set, _ = RateSet.objects.update_or_create(
                version=opts["rate_version"],
                defaults={
                    "scheme_name": scheme or "",
                    "effective_date": eff_date,
                    "source_file": os.path.basename(path),
                },
            )
            rate_set.factors.all().delete()

            rows: list[RateFactor] = []
            rows += self._base_rate(wb, rate_set)
            rows += self._exact_sheet(wb, rate_set, "Neutered", "neutered", key_cols=(1, 0), data_start=2)
            rows += self._exact_sheet(wb, rate_set, "Chipped", "chipped", key_cols=(0,), data_start=1)
            rows += self._exact_sheet(wb, rate_set, "Aggressive", "aggressive", key_cols=(0,), data_start=1)
            rows += self._exact_sheet(wb, rate_set, "Is pet yours", "is_owner", key_cols=(0,), data_start=1)
            rows += self._exact_sheet(wb, rate_set, "UK resident", "uk_resident", key_cols=(0,), data_start=1)
            rows += self._exact_sheet(wb, rate_set, "Kept at address", "kept_at_address", key_cols=(0,), data_start=1)
            rows += self._exact_sheet(wb, rate_set, "Trade or business", "trade_business", key_cols=(0,), data_start=1)
            rows += self._exact_sheet(wb, rate_set, "Multipet", "multipet", key_cols=(0,), data_start=1)
            rows += self._vol_excess(wb, rate_set)
            rows += self._postcode(wb, rate_set)
            rows += self._breed(wb, rate_set)
            rows += self._band_sheet(wb, rate_set, "Age in Months", "age_months", band_col=0, data_start=1)
            rows += self._gender_age(wb, rate_set)
            rows += self._band_sheet(wb, rate_set, "Pet Price", "pet_price", band_col=0, data_start=1)
            rows += self._band_sheet(wb, rate_set, "Policyholder Age", "policyholder_age", band_col=1, data_start=2)
            rows += self._compulsory_excess(rate_set)

            RateFactor.objects.bulk_create(rows, batch_size=1000)

            if opts["activate"]:
                rate_set.activate()

        self.stdout.write(self.style.SUCCESS(
            f"Imported {len(rows)} rate factors into RateSet {rate_set.version}"
            + (" (activated)" if opts["activate"] else "")
        ))

    # -- meta ---------------------------------------------------------------
    def _read_meta(self, wb):
        scheme = eff = None
        if "UWchanges" in wb.sheetnames:
            ws = wb["UWchanges"]
            grid = list(ws.iter_rows(min_row=1, max_row=3, max_col=2, values_only=True))
            for label, val in grid:
                if isinstance(label, str) and label.strip().upper() == "SCHEME":
                    scheme = val
                if isinstance(label, str) and label.strip().upper() == "DATE":
                    eff = getattr(val, "date", lambda: None)()
        return scheme, eff

    def _ensure_cover_levels(self):
        for c in pc.COVER_LEVELS:
            CoverLevel.objects.update_or_create(
                code=c["code"],
                defaults={
                    "name": c["name"], "cover_type": c["cover_type"],
                    "vet_fee_limit": c["vet_fee_limit"], "is_lifetime": c["is_lifetime"],
                    "display_order": c["column"],
                },
            )

    # -- helpers that emit RateFactor rows ---------------------------------
    def _data_rows(self, ws, first_data_col):
        """Yield rows that carry numeric/Decline data in the cover columns."""
        for row in ws.iter_rows(min_row=1, values_only=True):
            window = row[first_data_col:first_data_col + 12]
            if any(isinstance(v, (int, float)) or _is_decline(v) for v in window):
                yield row

    def _emit_12(self, rate_set, factor, key, band, values12):
        out = []
        bmin, bmax = (band if band else (None, None))
        for (animal, cover), raw in zip(COVER_SLOTS, values12):
            if _is_decline(raw):
                out.append(RateFactor(rate_set=rate_set, factor=factor, animal=animal,
                                      cover_level=cover, key=key or "", band_min=bmin,
                                      band_max=bmax, value=None, is_decline=True))
            else:
                val = _to_decimal(raw)
                if val is None:
                    continue
                out.append(RateFactor(rate_set=rate_set, factor=factor, animal=animal,
                                      cover_level=cover, key=key or "", band_min=bmin,
                                      band_max=bmax, value=val, is_decline=False))
        return out

    def _base_rate(self, wb, rate_set):
        ws = wb["CoverLevel"]
        for row in ws.iter_rows(min_row=1, values_only=True):
            if isinstance(row[0], str) and row[0].strip().lower() == "base rate":
                return self._emit_12(rate_set, "base_rate", "base", None, list(row[1:13]))
        raise CommandError("Could not find 'Base Rate' row on CoverLevel tab")

    def _exact_sheet(self, wb, rate_set, sheet, factor, key_cols, data_start):
        ws = wb[sheet]
        out = []
        for row in self._data_rows(ws, data_start):
            parts = [row[c] for c in key_cols]
            if any(p is None or str(p).strip() == "" for p in parts):
                continue  # header / limit row, not real data
            key = " ".join(str(p).strip() for p in parts)
            out += self._emit_12(rate_set, factor, key, None, list(row[data_start:data_start + 12]))
        return out

    def _band_sheet(self, wb, rate_set, sheet, factor, band_col, data_start):
        ws = wb[sheet]
        out = []
        for row in self._data_rows(ws, data_start):
            band = _parse_band(row[band_col])
            if band is None:
                continue
            out += self._emit_12(rate_set, factor, "", band, list(row[data_start:data_start + 12]))
        return out

    def _gender_age(self, wb, rate_set):
        ws = wb["Gender & Age"]
        out = []
        for row in self._data_rows(ws, 2):
            band = _parse_band(row[0])       # age band in col A
            gender = str(row[1]).strip()      # gender in col B
            if band is None:
                continue
            out += self._emit_12(rate_set, "gender_age", gender, band, list(row[2:14]))
        return out

    def _vol_excess(self, wb, rate_set):
        ws = wb["Voluntary excess - Copay"]
        out = []
        for row in self._data_rows(ws, 1):
            a = row[0]
            if not isinstance(a, (int, float)):
                continue  # header / limit row
            key = "0" if abs(a) < 1e-9 else str(Decimal(str(a)).normalize())
            out += self._emit_12(rate_set, "vol_excess", key, None, list(row[1:13]))
        return out

    def _postcode(self, wb, rate_set):
        ws = wb["Postcode"]
        out = []
        for row in self._data_rows(ws, 1):
            if row[0] is None or str(row[0]).strip() == "":
                continue  # header / limit row
            area = str(row[0]).strip()
            out += self._emit_12(rate_set, "postcode", area, None, list(row[1:13]))
        return out

    def _breed(self, wb, rate_set):
        """Dog breeds (rows 9–314) use the Dog columns; Cat breeds (316–493) the Cat columns."""
        ws = wb["Breed"]
        out = []
        section = None  # 'dog' | 'cat'
        for row in ws.iter_rows(min_row=1, values_only=True):
            label = row[0]
            if isinstance(label, str):
                norm = label.strip().lower()
                if norm == "dog breed":
                    section = "dog"
                    continue
                if norm == "cat breed":
                    section = "cat"
                    continue
            if section is None or not isinstance(label, str) or not label.strip():
                continue
            slots = DOG_SLOTS if section == "dog" else CAT_SLOTS
            values = list(row[1:7]) if section == "dog" else list(row[7:13])
            if not any(isinstance(v, (int, float)) or _is_decline(v) for v in values):
                continue
            breed = label.strip()
            for (animal, cover), raw in zip(slots, values):
                if _is_decline(raw):
                    out.append(RateFactor(rate_set=rate_set, factor="breed", animal=animal,
                                          cover_level=cover, key=breed, value=None, is_decline=True))
                else:
                    val = _to_decimal(raw)
                    if val is None:
                        continue
                    out.append(RateFactor(rate_set=rate_set, factor="breed", animal=animal,
                                          cover_level=cover, key=breed, value=val))
        return out

    def _compulsory_excess(self, rate_set):
        """Age-banded compulsory excess (display only). cover_level='all'."""
        spec = {
            "dog": [(0, 95, 125), (96, None, 275)],
            "cat": [(0, 119, 125), (120, None, 275)],
        }
        out = []
        for animal, bands in spec.items():
            for lo, hi, amount in bands:
                out.append(RateFactor(rate_set=rate_set, factor="compulsory_excess",
                                      animal=animal, cover_level="all", key="",
                                      band_min=lo, band_max=hi, value=Decimal(amount)))
        return out
