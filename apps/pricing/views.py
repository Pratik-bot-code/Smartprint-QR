from __future__ import annotations

from decimal import Decimal
import json
from django.contrib import messages
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from apps.core.audit import record_audit
from apps.documents.models import UploadedDocument
from apps.documents.views import get_or_create_customer_token
from apps.pricing.models import ExtraService, PaperSizeConfig, PricingRule, ShopPricingProfile
from apps.pricing.services import PricingCalculationError, calculate_item_quote, calculate_order_totals
from apps.shops.permissions import get_active_shop_and_membership, shop_staff_required
from apps.shops.models import Shop


@require_POST
def quote_order_api(request, shop_slug: str):
    """Server-side live price quote endpoint for the customer configurator."""
    shop = get_object_or_404(Shop, slug=shop_slug, is_active=True)
    customer_token = get_or_create_customer_token(request)

    try:
        body = json.loads(request.body.decode("utf-8") or "{}")
    except json.JSONDecodeError:
        return JsonResponse({"error": "Invalid JSON payload."}, status=400)

    items = body.get("items") or []
    if not items:
        return JsonResponse({"error": "No documents in quote request."}, status=400)

    item_quotes = []
    item_breakdowns = []
    for cfg in items:
        doc = UploadedDocument.objects.filter(
            id=cfg.get("document_id"),
            shop=shop,
            customer_session_token=customer_token,
        ).exclude(status__in=[UploadedDocument.Status.DELETED, UploadedDocument.Status.CORRUPT]).first()
        if doc is None:
            return JsonResponse({"error": "Document not found in your session."}, status=404)
        try:
            q = calculate_item_quote(
                shop=shop,
                document_page_count=doc.page_count,
                paper_size=cfg.get("paper_size", "A4"),
                paper_type=cfg.get("paper_type", "standard"),
                color_mode=cfg.get("color_mode", "bw"),
                duplex_mode=cfg.get("duplex_mode", "single"),
                orientation=cfg.get("orientation", "portrait"),
                copies=cfg.get("copies", 1),
                page_selection_mode=cfg.get("page_selection_mode", "all"),
                page_range_text=cfg.get("page_range_text", ""),
                pages_per_sheet=cfg.get("pages_per_sheet", 1),
                extra_service_codes=cfg.get("extra_services", []),
            )
        except PricingCalculationError as exc:
            return JsonResponse({"error": f"{doc.original_filename}: {exc}"}, status=400)

        item_quotes.append(q)
        item_breakdowns.append(
            {
                "document_id": str(doc.id),
                "filename": doc.original_filename,
                "selected_page_count": q.selected_page_count,
                "printed_sides_per_copy": q.printed_sides_per_copy,
                "physical_sheets_per_copy": q.physical_sheets_per_copy,
                "total_printed_sides": q.total_printed_sides,
                "total_physical_sheets": q.total_physical_sheets,
                "unit_rate": str(q.unit_rate),
                "charge_unit": q.charge_unit,
                "print_subtotal": str(q.print_subtotal),
                "extras_subtotal": str(q.extras_subtotal),
                "line_total": str(q.line_total),
                "extra_breakdown": q.extra_breakdown,
            }
        )

    totals = calculate_order_totals(shop, item_quotes)
    return JsonResponse(
        {
            "items": item_breakdowns,
            "summary": totals["price_snapshot"],
        }
    )


@shop_staff_required("can_manage_pricing")
def pricing_dashboard_view(request):
    shop, _ = get_active_shop_and_membership(request, "can_manage_pricing")
    profile, _ = ShopPricingProfile.objects.get_or_create(shop=shop)

    if request.method == "POST":
        action = request.POST.get("action")
        if action == "update_profile":
            profile.minimum_order_charge = Decimal(request.POST.get("minimum_order_charge") or "0")
            profile.tax_percentage = Decimal(request.POST.get("tax_percentage") or "0")
            profile.discount_percentage = Decimal(request.POST.get("discount_percentage") or "0")
            profile.bulk_discount_threshold_sheets = max(1, int(request.POST.get("bulk_discount_threshold_sheets") or "50"))
            profile.bulk_discount_percentage = Decimal(request.POST.get("bulk_discount_percentage") or "0")
            profile.is_example_rates = False
            profile.save()
            record_audit(action="pricing.profile_updated", shop=shop, actor=request.user, target_type="ShopPricingProfile", target_id=profile.id, request=request)
            messages.success(request, "Shop pricing profile updated.")
        elif action == "update_rules":
            rules_to_update = []
            for rule in shop.pricing_rules.all():
                single_val = request.POST.get(f"single_{rule.id}")
                double_val = request.POST.get(f"double_{rule.id}")
                unit_val = request.POST.get(f"unit_{rule.id}")
                active_val = bool(request.POST.get(f"active_{rule.id}"))
                if single_val is not None and double_val is not None:
                    rule.single_side_price = Decimal(single_val)
                    rule.double_side_price = Decimal(double_val)
                    if unit_val in {PricingRule.ChargeUnit.PER_SIDE, PricingRule.ChargeUnit.PER_SHEET}:
                        rule.charge_unit = unit_val
                    rule.is_active = active_val
                    rules_to_update.append(rule)
            if rules_to_update:
                PricingRule.objects.bulk_update(
                    rules_to_update,
                    ["single_side_price", "double_side_price", "charge_unit", "is_active"],
                )
            profile.is_example_rates = False
            profile.save(update_fields=["is_example_rates", "updated_at"])
            record_audit(action="pricing.rules_updated", shop=shop, actor=request.user, target_type="Shop", target_id=shop.id, request=request)
            messages.success(request, "Printing rates saved.")
        elif action == "update_papers":
            papers_to_update = []
            for paper in shop.paper_configs.all():
                paper.is_enabled = bool(request.POST.get(f"paper_enabled_{paper.id}"))
                paper.supports_duplex = bool(request.POST.get(f"paper_duplex_{paper.id}"))
                papers_to_update.append(paper)
            if papers_to_update:
                PaperSizeConfig.objects.bulk_update(papers_to_update, ["is_enabled", "supports_duplex"])
            record_audit(action="pricing.papers_updated", shop=shop, actor=request.user, target_type="Shop", target_id=shop.id, request=request)
            messages.success(request, "Paper size capabilities updated.")
        elif action == "add_service":
            name = (request.POST.get("service_name") or "").strip()
            code = (request.POST.get("service_code") or "").strip().lower().replace(" ", "_")
            price = Decimal(request.POST.get("service_price") or "0")
            ptype = request.POST.get("service_type") or ExtraService.PricingType.PER_ITEM
            if name and code:
                ExtraService.objects.update_or_create(
                    shop=shop,
                    code=code,
                    defaults={"name": name, "price": price, "pricing_type": ptype, "is_active": True},
                )
                record_audit(action="pricing.extra_service_saved", shop=shop, actor=request.user, target_type="Shop", target_id=shop.id, request=request)
                messages.success(request, f"Extra service '{name}' saved.")
        return redirect("dashboard:pricing")

    return render(
        request,
        "dashboard/pricing.html",
        {
            "shop": shop,
            "profile": profile,
            "rules": shop.pricing_rules.all(),
            "paper_configs": shop.paper_configs.all(),
            "extra_services": shop.extra_services.all(),
        },
    )
