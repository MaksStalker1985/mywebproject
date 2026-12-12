import django.db.models.deletion
import django.utils.timezone
from django.db import migrations, models

import payments.models


def fill_keys(apps, schema_editor):
    # Ключи и лимит устройств для уже выданных лицензий
    License = apps.get_model("payments", "License")
    used = set()
    for lic in License.objects.select_related("product", "edition__subscription_type"):
        key = payments.models.new_license_key()
        while key in used:
            key = payments.models.new_license_key()
        used.add(key)
        kind = lic.edition.subscription_type if lic.edition_id else None
        lic.key = key
        lic.max_devices = (kind.devices if kind is not None and kind.devices else None) or lic.product.license_devices
        lic.save(update_fields=["key", "max_devices"])


class Migration(migrations.Migration):

    dependencies = [
        ("payments", "0011_order_language_receipt"),
    ]

    operations = [
        migrations.AddField(
            model_name="license",
            name="key",
            field=models.CharField(editable=False, max_length=29, null=True, verbose_name="ключ"),
        ),
        migrations.AddField(
            model_name="license",
            name="max_devices",
            field=models.PositiveSmallIntegerField(blank=True, help_text="Пусто — без ограничения.", null=True,
                                                   verbose_name="устройств"),
        ),
        migrations.RunPython(fill_keys, migrations.RunPython.noop),
        migrations.AlterField(
            model_name="license",
            name="key",
            field=models.CharField(default=payments.models.new_license_key, editable=False, max_length=29,
                                   unique=True, verbose_name="ключ"),
        ),
        migrations.CreateModel(
            name="LicenseActivation",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("device_id", models.CharField(max_length=128, verbose_name="ID устройства")),
                ("device_name", models.CharField(blank=True, max_length=100, verbose_name="устройство")),
                ("created_at", models.DateTimeField(auto_now_add=True, verbose_name="активировано")),
                ("last_seen_at", models.DateTimeField(default=django.utils.timezone.now,
                                                      verbose_name="последняя проверка")),
                ("license", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="activations",
                                              to="payments.license", verbose_name="лицензия")),
            ],
            options={
                "verbose_name": "активация",
                "verbose_name_plural": "активации",
                "ordering": ["created_at"],
                "constraints": [models.UniqueConstraint(fields=("license", "device_id"),
                                                        name="one_activation_per_device")],
            },
        ),
    ]
