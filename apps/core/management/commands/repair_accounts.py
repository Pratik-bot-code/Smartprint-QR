from django.core.management.base import BaseCommand
from django.db import transaction
from django.db.models import Count

from apps.core.models import User, normalize_phone
from apps.shops.models import Shop, ShopStaff
from apps.shops.services import ensure_shop_defaults


class Command(BaseCommand):
    help = "Safely inspect and repair user/shop/staff database relationships without deleting any records."

    def add_arguments(self, parser):
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Report inconsistencies without modifying the database.",
        )

    @transaction.atomic
    def handle(self, *args, **options):
        dry_run = options["dry_run"]
        repairs = 0

        # 1. Normalize user emails & phones
        for user in User.objects.all().order_by("date_joined"):
            norm_email = (user.email or "").strip().lower()
            norm_phone = normalize_phone(user.phone)
            if user.email != norm_email or user.normalized_phone != norm_phone:
                repairs += 1
                self.stdout.write(f"Normalize user '{user.username}': email={norm_email}, phone={norm_phone}")
                if not dry_run:
                    user.email = norm_email
                    user.normalized_phone = norm_phone
                    user.save(update_fields=["email", "normalized_phone"])

        # 2. Ensure every Shop has an active OWNER ShopStaff link, correct owner role, and default config/QR
        for shop in Shop.objects.select_related("owner").all():
            owner = shop.owner
            if owner.role != User.Role.SHOP_OWNER and owner.role != User.Role.PLATFORM_ADMIN:
                repairs += 1
                self.stdout.write(f"Fix owner role for '{owner.username}' -> shop_owner")
                if not dry_run:
                    owner.role = User.Role.SHOP_OWNER
                    owner.save(update_fields=["role"])

            membership = ShopStaff.objects.filter(shop=shop, user=owner).first()
            if membership is None or membership.role != ShopStaff.StaffRole.OWNER or not membership.is_active:
                repairs += 1
                self.stdout.write(f"Repair OWNER membership for '{owner.username}' @ '{shop.name}'")
                if not dry_run:
                    ShopStaff.objects.update_or_create(
                        shop=shop,
                        user=owner,
                        defaults={"role": ShopStaff.StaffRole.OWNER, "is_active": True},
                    )

            missing_defaults = (
                not hasattr(shop, "settings")
                or not hasattr(shop, "qr_code")
                or not hasattr(shop, "pricing_profile")
                or not hasattr(shop, "subscription")
            )
            if missing_defaults:
                repairs += 1
                self.stdout.write(f"Restore missing defaults/QR for shop '{shop.name}'")
                if not dry_run:
                    ensure_shop_defaults(shop)

        # 3. Check for duplicate normalized phone numbers (informational only; preserves all accounts)
        dup_phones = list(
            User.objects.exclude(normalized_phone="")
            .values("normalized_phone")
            .annotate(cnt=Count("id"))
            .filter(cnt__gt=1)
        )
        for dp in dup_phones:
            usernames = list(
                User.objects.filter(normalized_phone=dp["normalized_phone"]).values_list("username", flat=True)
            )
            self.stdout.write(
                self.style.WARNING(
                    f"Duplicate phone {dp['normalized_phone']} shared by legacy users: {', '.join(usernames)} (kept intact)"
                )
            )

        if dry_run:
            transaction.set_rollback(True)
            self.stdout.write(self.style.SUCCESS(f"Dry-run complete. {repairs} repair(s) identified."))
        else:
            self.stdout.write(self.style.SUCCESS(f"Account & shop repair complete. {repairs} repair(s) applied."))
