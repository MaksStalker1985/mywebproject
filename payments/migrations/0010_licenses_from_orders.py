from django.db import migrations


def licenses_from_orders(apps, schema_editor):
    """Все уже оплаченные заказы становятся бессрочными лицензиями — доступ покупателей не меняется."""
    Order = apps.get_model("payments", "Order")
    License = apps.get_model("payments", "License")
    for o in Order.objects.filter(status="paid", product__isnull=False).iterator():
        License.objects.get_or_create(order=o, product_id=o.product_id, defaults={
            "user_id": o.user_id, "edition_id": o.edition_id, "edition_name": o.edition_name,
            "starts_at": o.paid_at or o.created_at, "provider": o.provider,
        })


class Migration(migrations.Migration):
    dependencies = [("payments", "0009_licenses")]
    operations = [migrations.RunPython(licenses_from_orders, migrations.RunPython.noop)]
