from django.core.management.base import BaseCommand
from django.db import transaction

from apps.core.models import User
from apps.printing.models import Printer
from apps.printing.services import register_or_issue_agent_credentials
from apps.shops.models import Shop
from apps.shops.services import ensure_shop_defaults


class Command(BaseCommand):
    help = "Seed a demonstration printing shop, owner account, pricing rules, QR code, and sample printer."

    @transaction.atomic
    def handle(self, *args, **options):
        owner, created = User.objects.get_or_create(
            username="demo_owner",
            defaults={
                "email": "owner@smartprintqr.local",
                "role": User.Role.SHOP_OWNER,
                "phone": "+919800000001",
                "is_email_verified": True,
            },
        )
        if created:
            owner.set_password("SmartPrintDemo#2026")
            owner.save()

        shop, shop_created = Shop.objects.get_or_create(
            slug="smartprint-demo-hub",
            defaults={
                "owner": owner,
                "name": "SmartPrint Demo Hub",
                "tagline": "Instant QR Printing • Documents • Passport Photos",
                "address_line1": "12 MG Road, Tech Plaza Ground Floor",
                "city": "Bengaluru",
                "state": "Karnataka",
                "pincode": "560001",
                "contact_phone": "+919800000001",
                "contact_email": "owner@smartprintqr.local",
            },
        )
        ensure_shop_defaults(shop)

        if not shop.printers.exists():
            Printer.objects.create(
                shop=shop,
                name="Microsoft Print to PDF",
                driver_name="Microsoft Print To PDF",
                is_default=True,
                is_online=True,
                supports_color=True,
                supports_duplex=False,
                supported_paper_sizes=["A4", "A5", "LEGAL"],
            )

        if not shop.print_agents.exists():
            device, raw_token = register_or_issue_agent_credentials(
                shop=shop,
                device_name="Counter Windows PC",
                device_identifier="demo-counter-pc",
                actor=owner,
            )
            self.stdout.write(
                self.style.WARNING(
                    f"Demo Agent Credentials -> Device ID: {device.device_identifier} | Token: {raw_token}"
                )
            )

        self.stdout.write(
            self.style.SUCCESS(
                f"Seeded shop '{shop.name}' (slug={shop.slug}, qr_url=/q/{shop.public_token}/). "
                f"Owner login: demo_owner / SmartPrintDemo#2026"
            )
        )
