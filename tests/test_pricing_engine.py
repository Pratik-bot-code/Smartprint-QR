from decimal import Decimal
import pytest

from apps.pricing.services import PricingCalculationError, calculate_item_quote, calculate_order_totals, parse_page_selection


@pytest.mark.django_db
def test_page_selection_validation():
    assert parse_page_selection("all", "", 4) == [1, 2, 3, 4]
    assert parse_page_selection("odd", "", 5) == [1, 3, 5]
    assert parse_page_selection("even", "", 5) == [2, 4]
    assert parse_page_selection("range", "1-2, 4", 5) == [1, 2, 4]

    with pytest.raises(PricingCalculationError):
        parse_page_selection("range", "1-6", 5)

    with pytest.raises(PricingCalculationError):
        parse_page_selection("even", "", 1)


@pytest.mark.django_db
def test_server_side_pricing_duplex_nup_extras_and_min_order(shop_factory):
    _, shop = shop_factory()
    profile = shop.pricing_profile
    profile.minimum_order_charge = Decimal("20.00")
    profile.tax_percentage = Decimal("18.00")
    profile.save()

    # 5 pages, 2 per sheet => ceil(5/2) = 3 printed sides; double-sided => ceil(3/2) = 2 physical sheets
    # Example A4 BW double-side rate = 1.50 per side * 3 sides = 4.50; 2 copies = 9.00
    quote = calculate_item_quote(
        shop=shop,
        document_page_count=5,
        paper_size="A4",
        paper_type="standard",
        color_mode="bw",
        duplex_mode="double",
        copies=2,
        page_selection_mode="all",
        pages_per_sheet=2,
        extra_service_codes=["stapling"],  # 5.00 per item * 2 copies = 10.00
    )
    assert quote.printed_sides_per_copy == 3
    assert quote.physical_sheets_per_copy == 2
    assert quote.total_printed_sides == 6
    assert quote.total_physical_sheets == 4
    assert quote.print_subtotal == Decimal("9.00")
    assert quote.extras_subtotal == Decimal("10.00")
    assert quote.line_total == Decimal("19.00")

    totals = calculate_order_totals(shop, [quote])
    # Min order is 20.00 -> adjustment +1.00; tax 18% of 20.00 = 3.60; grand_total = 23.60
    assert totals["minimum_order_adjustment"] == Decimal("1.00")
    assert totals["tax_amount"] == Decimal("3.60")
    assert totals["grand_total"] == Decimal("23.60")
