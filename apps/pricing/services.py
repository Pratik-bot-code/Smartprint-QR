from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP
import math
import re
from typing import Iterable

from apps.pricing.models import (
    ColorMode,
    ExtraService,
    PaperSizeCode,
    PaperSizeConfig,
    PaperType,
    PricingRule,
    ShopPricingProfile,
)
from apps.shops.models import Shop


class PricingCalculationError(ValueError):
    """Raised when print configuration or pricing rules are invalid."""


TWOPLACES = Decimal("0.01")


def _q(val: Decimal) -> Decimal:
    return val.quantize(TWOPLACES, rounding=ROUND_HALF_UP)


DEFAULT_PAPER_SPECS = [
    (PaperSizeCode.A4, "A4 (210 x 297 mm)", 210.0, 297.0, True),
    (PaperSizeCode.A3, "A3 (297 x 420 mm)", 297.0, 420.0, True),
    (PaperSizeCode.A5, "A5 (148 x 210 mm)", 148.0, 210.0, True),
    (PaperSizeCode.LEGAL, "Legal (216 x 356 mm)", 216.0, 356.0, True),
    (PaperSizeCode.PHOTO_4X6, "Photo 4x6 (102 x 152 mm)", 101.6, 152.4, False),
    (PaperSizeCode.PHOTO_A4, "Photo A4 Sheet (210 x 297 mm)", 210.0, 297.0, False),
]

# Configurable example starting rates (marked is_example_rates=True until shop edits them)
DEFAULT_EXAMPLE_RULES = [
    (PaperSizeCode.A4, PaperType.STANDARD, ColorMode.BW, PricingRule.ChargeUnit.PER_SIDE, Decimal("2.00"), Decimal("1.50")),
    (PaperSizeCode.A4, PaperType.STANDARD, ColorMode.COLOR, PricingRule.ChargeUnit.PER_SIDE, Decimal("10.00"), Decimal("9.00")),
    (PaperSizeCode.A4, PaperType.THICK_BOND, ColorMode.BW, PricingRule.ChargeUnit.PER_SIDE, Decimal("4.00"), Decimal("3.50")),
    (PaperSizeCode.A4, PaperType.THICK_BOND, ColorMode.COLOR, PricingRule.ChargeUnit.PER_SIDE, Decimal("15.00"), Decimal("13.00")),
    (PaperSizeCode.A3, PaperType.STANDARD, ColorMode.BW, PricingRule.ChargeUnit.PER_SIDE, Decimal("5.00"), Decimal("4.50")),
    (PaperSizeCode.A3, PaperType.STANDARD, ColorMode.COLOR, PricingRule.ChargeUnit.PER_SIDE, Decimal("25.00"), Decimal("22.00")),
    (PaperSizeCode.A5, PaperType.STANDARD, ColorMode.BW, PricingRule.ChargeUnit.PER_SIDE, Decimal("1.50"), Decimal("1.25")),
    (PaperSizeCode.A5, PaperType.STANDARD, ColorMode.COLOR, PricingRule.ChargeUnit.PER_SIDE, Decimal("8.00"), Decimal("7.00")),
    (PaperSizeCode.LEGAL, PaperType.STANDARD, ColorMode.BW, PricingRule.ChargeUnit.PER_SIDE, Decimal("3.00"), Decimal("2.50")),
    (PaperSizeCode.LEGAL, PaperType.STANDARD, ColorMode.COLOR, PricingRule.ChargeUnit.PER_SIDE, Decimal("12.00"), Decimal("11.00")),
    (PaperSizeCode.PHOTO_4X6, PaperType.GLOSSY_PHOTO, ColorMode.COLOR, PricingRule.ChargeUnit.PER_SHEET, Decimal("20.00"), Decimal("20.00")),
    (PaperSizeCode.PHOTO_4X6, PaperType.MATTE_PHOTO, ColorMode.COLOR, PricingRule.ChargeUnit.PER_SHEET, Decimal("20.00"), Decimal("20.00")),
    (PaperSizeCode.PHOTO_A4, PaperType.GLOSSY_PHOTO, ColorMode.COLOR, PricingRule.ChargeUnit.PER_SHEET, Decimal("40.00"), Decimal("40.00")),
    (PaperSizeCode.PHOTO_A4, PaperType.MATTE_PHOTO, ColorMode.COLOR, PricingRule.ChargeUnit.PER_SHEET, Decimal("40.00"), Decimal("40.00")),
]

DEFAULT_EXTRA_SERVICES = [
    ("stapling", "Corner Stapling", "Neat staple finish per document", Decimal("5.00"), ExtraService.PricingType.PER_ITEM),
    ("spiral_binding", "Spiral Binding", "Plastic coil binding with transparent front cover", Decimal("30.00"), ExtraService.PricingType.PER_ITEM),
    ("lamination", "A4 Lamination", "Glossy protective lamination", Decimal("20.00"), ExtraService.PricingType.PER_SHEET),
]


def ensure_default_pricing_for_shop(shop: Shop) -> None:
    """Create configurable example rates and paper sizes for a newly registered shop."""
    ShopPricingProfile.objects.get_or_create(shop=shop)
    for code, name, w, h, duplex in DEFAULT_PAPER_SPECS:
        PaperSizeConfig.objects.get_or_create(
            shop=shop,
            code=code,
            defaults={
                "display_name": name,
                "width_mm": w,
                "height_mm": h,
                "supports_duplex": duplex,
                "is_enabled": True,
            },
        )
    for psize, ptype, cmode, unit, single_p, double_p in DEFAULT_EXAMPLE_RULES:
        PricingRule.objects.get_or_create(
            shop=shop,
            paper_size=psize,
            paper_type=ptype,
            color_mode=cmode,
            defaults={
                "charge_unit": unit,
                "single_side_price": single_p,
                "double_side_price": double_p,
                "is_active": True,
            },
        )
    for code, name, desc, price, ptype in DEFAULT_EXTRA_SERVICES:
        ExtraService.objects.get_or_create(
            shop=shop,
            code=code,
            defaults={
                "name": name,
                "description": desc,
                "price": price,
                "pricing_type": ptype,
                "is_active": True,
            },
        )


def parse_page_selection(mode: str, range_text: str, total_pages: int) -> list[int]:
    """Validate and expand customer page selection against the real document page count."""
    if total_pages < 1:
        raise PricingCalculationError("Document has no printable pages.")

    mode = (mode or "all").lower()
    if mode == "all":
        return list(range(1, total_pages + 1))
    if mode == "odd":
        pages = [p for p in range(1, total_pages + 1) if p % 2 == 1]
        if not pages:
            raise PricingCalculationError("No odd pages exist in this document.")
        return pages
    if mode == "even":
        pages = [p for p in range(1, total_pages + 1) if p % 2 == 0]
        if not pages:
            raise PricingCalculationError("This 1-page document has no even pages.")
        return pages
    if mode in {"range", "selected"}:
        cleaned = (range_text or "").strip()
        if not cleaned:
            raise PricingCalculationError("Please enter page numbers or ranges (e.g. 1-3, 5).")
        if not re.fullmatch(r"[0-9,\-\s]+", cleaned):
            raise PricingCalculationError("Invalid characters in page range. Use numbers, commas, and hyphens only.")
        chosen: set[int] = set()
        for part in cleaned.split(","):
            part = part.strip()
            if not part:
                continue
            if "-" in part:
                bounds = part.split("-")
                if len(bounds) != 2 or not bounds[0].strip().isdigit() or not bounds[1].strip().isdigit():
                    raise PricingCalculationError(f"Invalid range segment '{part}'.")
                start, end = int(bounds[0].strip()), int(bounds[1].strip())
                if start < 1 or end < start or end > total_pages:
                    raise PricingCalculationError(
                        f"Page range '{part}' is out of bounds (document has {total_pages} pages)."
                    )
                chosen.update(range(start, end + 1))
            else:
                num = int(part)
                if num < 1 or num > total_pages:
                    raise PricingCalculationError(
                        f"Page {num} is out of bounds (document has {total_pages} pages)."
                    )
                chosen.add(num)
        if not chosen:
            raise PricingCalculationError("No valid pages selected.")
        return sorted(chosen)

    raise PricingCalculationError(f"Unsupported page selection mode '{mode}'.")


@dataclass
class ItemQuote:
    selected_pages: list[int]
    selected_page_count: int
    pages_per_sheet: int
    copies: int
    printed_sides_per_copy: int
    physical_sheets_per_copy: int
    total_printed_sides: int
    total_physical_sheets: int
    unit_rate: Decimal
    charge_unit: str
    print_subtotal: Decimal
    extras_subtotal: Decimal
    line_total: Decimal
    extra_breakdown: list[dict]
    rule_snapshot: dict


def calculate_item_quote(
    *,
    shop: Shop,
    document_page_count: int,
    paper_size: str,
    paper_type: str = PaperType.STANDARD,
    color_mode: str = ColorMode.BW,
    duplex_mode: str = "single",
    orientation: str = "portrait",
    copies: int = 1,
    page_selection_mode: str = "all",
    page_range_text: str = "",
    pages_per_sheet: int = 1,
    extra_service_codes: Iterable[str] = (),
) -> ItemQuote:
    """Authoritative server-side price & sheet calculation for a single print configuration."""
    copies = int(copies)
    if copies < 1 or copies > 1000:
        raise PricingCalculationError("Copies must be between 1 and 1000.")

    pages_per_sheet = int(pages_per_sheet)
    if pages_per_sheet not in {1, 2, 4, 6, 9}:
        raise PricingCalculationError("Pages per sheet must be 1, 2, 4, 6, or 9.")

    if duplex_mode not in {"single", "double"}:
        raise PricingCalculationError("Duplex mode must be 'single' or 'double'.")

    if orientation not in {"portrait", "landscape"}:
        raise PricingCalculationError("Orientation must be 'portrait' or 'landscape'.")

    paper_cfg = PaperSizeConfig.objects.filter(shop=shop, code=paper_size, is_enabled=True).first()
    if paper_cfg is None:
        raise PricingCalculationError(f"Paper size '{paper_size}' is not enabled for this shop.")

    if duplex_mode == "double" and not paper_cfg.supports_duplex:
        raise PricingCalculationError(f"{paper_cfg.display_name} only supports single-sided printing.")

    rule = PricingRule.objects.filter(
        shop=shop,
        paper_size=paper_size,
        paper_type=paper_type,
        color_mode=color_mode,
        is_active=True,
    ).first()
    if rule is None:
        raise PricingCalculationError(
            f"No active pricing rule found for {paper_size} / {paper_type} / {color_mode}."
        )

    selected_pages = parse_page_selection(page_selection_mode, page_range_text, document_page_count)
    selected_count = len(selected_pages)
    logical_sides_per_copy = math.ceil(selected_count / pages_per_sheet)

    if duplex_mode == "double" and logical_sides_per_copy > 1:
        physical_sheets_per_copy = math.ceil(logical_sides_per_copy / 2)
        unit_rate = rule.double_side_price
    else:
        physical_sheets_per_copy = logical_sides_per_copy
        unit_rate = rule.single_side_price

    total_printed_sides = logical_sides_per_copy * copies
    total_physical_sheets = physical_sheets_per_copy * copies

    if rule.charge_unit == PricingRule.ChargeUnit.PER_SHEET:
        billable_units = total_physical_sheets
    else:
        billable_units = total_printed_sides

    print_subtotal = _q(unit_rate * Decimal(billable_units))

    extra_breakdown: list[dict] = []
    extras_subtotal = Decimal("0.00")
    codes = [c for c in set(extra_service_codes or []) if c]
    if codes:
        services = ExtraService.objects.filter(shop=shop, code__in=codes, is_active=True)
        for svc in services:
            if svc.pricing_type == ExtraService.PricingType.PER_ITEM:
                svc_total = _q(svc.price * Decimal(copies))
            elif svc.pricing_type == ExtraService.PricingType.PER_SHEET:
                svc_total = _q(svc.price * Decimal(total_physical_sheets))
            else:
                svc_total = _q(svc.price)
            extras_subtotal += svc_total
            extra_breakdown.append(
                {
                    "code": svc.code,
                    "name": svc.name,
                    "pricing_type": svc.pricing_type,
                    "unit_price": str(svc.price),
                    "total": str(svc_total),
                }
            )

    line_total = _q(print_subtotal + extras_subtotal)
    rule_snapshot = {
        "rule_id": str(rule.id),
        "paper_size": paper_size,
        "paper_type": paper_type,
        "color_mode": color_mode,
        "charge_unit": rule.charge_unit,
        "single_side_price": str(rule.single_side_price),
        "double_side_price": str(rule.double_side_price),
        "applied_unit_rate": str(unit_rate),
        "billable_units": billable_units,
    }
    return ItemQuote(
        selected_pages=selected_pages,
        selected_page_count=selected_count,
        pages_per_sheet=pages_per_sheet,
        copies=copies,
        printed_sides_per_copy=logical_sides_per_copy,
        physical_sheets_per_copy=physical_sheets_per_copy,
        total_printed_sides=total_printed_sides,
        total_physical_sheets=total_physical_sheets,
        unit_rate=unit_rate,
        charge_unit=rule.charge_unit,
        print_subtotal=print_subtotal,
        extras_subtotal=extras_subtotal,
        line_total=line_total,
        extra_breakdown=extra_breakdown,
        rule_snapshot=rule_snapshot,
    )


def calculate_order_totals(shop: Shop, item_quotes: list[ItemQuote]) -> dict:
    """Compute authoritative order subtotal, discount, minimum order fee, tax, and grand total."""
    if not item_quotes:
        raise PricingCalculationError("At least one printable item is required.")

    profile, _ = ShopPricingProfile.objects.get_or_create(shop=shop)
    items_subtotal = _q(sum((q.line_total for q in item_quotes), Decimal("0.00")))
    total_sheets = sum(q.total_physical_sheets for q in item_quotes)
    total_sides = sum(q.total_printed_sides for q in item_quotes)

    # Apply higher of shop general discount or bulk sheet discount
    applied_discount_pct = profile.discount_percentage
    if (
        profile.bulk_discount_percentage > applied_discount_pct
        and total_sheets >= profile.bulk_discount_threshold_sheets
    ):
        applied_discount_pct = profile.bulk_discount_percentage

    discount_amount = _q(items_subtotal * applied_discount_pct / Decimal("100.00"))
    after_discount = _q(items_subtotal - discount_amount)

    min_order_adjustment = Decimal("0.00")
    if profile.minimum_order_charge > after_discount:
        min_order_adjustment = _q(profile.minimum_order_charge - after_discount)

    taxable_amount = _q(after_discount + min_order_adjustment)
    tax_amount = _q(taxable_amount * profile.tax_percentage / Decimal("100.00"))
    grand_total = _q(taxable_amount + tax_amount)

    snapshot = {
        "currency": getattr(getattr(shop, "settings", None), "currency", "INR"),
        "items_subtotal": str(items_subtotal),
        "applied_discount_percentage": str(applied_discount_pct),
        "discount_amount": str(discount_amount),
        "minimum_order_charge": str(profile.minimum_order_charge),
        "minimum_order_adjustment": str(min_order_adjustment),
        "tax_percentage": str(profile.tax_percentage),
        "tax_amount": str(tax_amount),
        "grand_total": str(grand_total),
        "total_physical_sheets": total_sheets,
        "total_printed_sides": total_sides,
        "is_example_rates": profile.is_example_rates,
    }
    return {
        "items_subtotal": items_subtotal,
        "discount_amount": discount_amount,
        "minimum_order_adjustment": min_order_adjustment,
        "tax_amount": tax_amount,
        "grand_total": grand_total,
        "total_physical_sheets": total_sheets,
        "total_printed_sides": total_sides,
        "price_snapshot": snapshot,
    }
