from __future__ import annotations

from decimal import Decimal
from django.db import models

from apps.core.models import TimeStampedUUIDModel


class PaperSizeCode(models.TextChoices):
    A4 = "A4", "A4 (210 x 297 mm)"
    A3 = "A3", "A3 (297 x 420 mm)"
    A5 = "A5", "A5 (148 x 210 mm)"
    LEGAL = "LEGAL", "Legal (216 x 356 mm)"
    PHOTO_4X6 = "PHOTO_4X6", "Photo 4x6 (102 x 152 mm)"
    PHOTO_A4 = "PHOTO_A4", "Photo A4 Sheet (210 x 297 mm)"


class PaperType(models.TextChoices):
    STANDARD = "standard", "Standard 75-80 GSM"
    THICK_BOND = "thick_bond", "Heavy / Bond 100-120 GSM"
    GLOSSY_PHOTO = "glossy_photo", "Glossy Photo Paper"
    MATTE_PHOTO = "matte_photo", "Matte Photo Paper"


class ColorMode(models.TextChoices):
    BW = "bw", "Black & White"
    COLOR = "color", "Full Colour"


class ShopPricingProfile(TimeStampedUUIDModel):
    """Shop-level minimum order, tax, and discount configuration."""

    shop = models.OneToOneField("shops.Shop", on_delete=models.CASCADE, related_name="pricing_profile")
    minimum_order_charge = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal("0.00"))
    tax_percentage = models.DecimalField(max_digits=5, decimal_places=2, default=Decimal("0.00"))
    discount_percentage = models.DecimalField(max_digits=5, decimal_places=2, default=Decimal("0.00"))
    bulk_discount_threshold_sheets = models.PositiveIntegerField(default=50)
    bulk_discount_percentage = models.DecimalField(max_digits=5, decimal_places=2, default=Decimal("0.00"))
    is_example_rates = models.BooleanField(
        default=True,
        help_text="True until the shop owner customizes and confirms their real shop rates.",
    )

    def __str__(self) -> str:
        return f"Pricing Profile: {self.shop.name}"


class PaperSizeConfig(TimeStampedUUIDModel):
    """Configurable paper sizes enabled per shop."""

    shop = models.ForeignKey("shops.Shop", on_delete=models.CASCADE, related_name="paper_configs")
    code = models.CharField(max_length=20, choices=PaperSizeCode.choices)
    display_name = models.CharField(max_length=80)
    width_mm = models.FloatField()
    height_mm = models.FloatField()
    supports_duplex = models.BooleanField(default=True)
    is_enabled = models.BooleanField(default=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["shop", "code"], name="uniq_shop_paper_size"),
        ]
        ordering = ["code"]

    def __str__(self) -> str:
        return f"{self.shop.name} - {self.display_name}"


class PricingRule(TimeStampedUUIDModel):
    """Per-shop pricing rule by paper size, paper type, and colour mode."""

    class ChargeUnit(models.TextChoices):
        PER_SIDE = "per_side", "Price per Printed Side"
        PER_SHEET = "per_sheet", "Price per Physical Sheet"

    shop = models.ForeignKey("shops.Shop", on_delete=models.CASCADE, related_name="pricing_rules")
    paper_size = models.CharField(max_length=20, choices=PaperSizeCode.choices)
    paper_type = models.CharField(max_length=20, choices=PaperType.choices, default=PaperType.STANDARD)
    color_mode = models.CharField(max_length=10, choices=ColorMode.choices)
    charge_unit = models.CharField(max_length=16, choices=ChargeUnit.choices, default=ChargeUnit.PER_SIDE)
    single_side_price = models.DecimalField(max_digits=10, decimal_places=2)
    double_side_price = models.DecimalField(max_digits=10, decimal_places=2)
    is_active = models.BooleanField(default=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["shop", "paper_size", "paper_type", "color_mode"],
                name="uniq_shop_pricing_rule",
            ),
        ]
        ordering = ["paper_size", "paper_type", "color_mode"]

    def __str__(self) -> str:
        return f"{self.shop.name}: {self.paper_size} {self.paper_type} {self.color_mode}"


class ExtraService(TimeStampedUUIDModel):
    """Configurable add-on finishing services (binding, lamination, stapling, photo cut)."""

    class PricingType(models.TextChoices):
        PER_ITEM = "per_item", "Per Document / Item"
        PER_SHEET = "per_sheet", "Per Printed Sheet"
        PER_ORDER = "per_order", "Flat Per Order"

    shop = models.ForeignKey("shops.Shop", on_delete=models.CASCADE, related_name="extra_services")
    code = models.SlugField(max_length=40)
    name = models.CharField(max_length=80)
    description = models.CharField(max_length=200, blank=True, default="")
    price = models.DecimalField(max_digits=10, decimal_places=2)
    pricing_type = models.CharField(max_length=16, choices=PricingType.choices, default=PricingType.PER_ITEM)
    is_active = models.BooleanField(default=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["shop", "code"], name="uniq_shop_extra_service"),
        ]
        ordering = ["name"]

    def __str__(self) -> str:
        return f"{self.name} (INR {self.price})"
