from django.db import migrations
from apps.core.models import normalize_phone


def backfill_users(apps, schema_editor):
    User = apps.get_model("core", "User")
    for user in User.objects.all().iterator():
        changed = False
        norm_email = (user.email or "").strip().lower()
        if user.email != norm_email:
            user.email = norm_email
            changed = True
        norm_phone = normalize_phone(user.phone or "")
        if user.normalized_phone != norm_phone:
            user.normalized_phone = norm_phone
            changed = True
        if changed:
            user.save(update_fields=["email", "normalized_phone"])


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0003_user_normalized_phone_user_core_user_role_f6ec93_idx"),
    ]

    operations = [
        migrations.RunPython(backfill_users, migrations.RunPython.noop),
    ]
