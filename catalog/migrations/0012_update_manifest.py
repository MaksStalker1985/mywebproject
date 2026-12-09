from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("catalog", "0011_upload_parts"),
    ]

    operations = [
        migrations.AddField(
            model_name="product",
            name="update_manifest",
            field=models.TextField(blank=True, verbose_name="манифест обновлений"),
        ),
        migrations.AddField(
            model_name="product",
            name="update_slug",
            field=models.SlugField(blank=True, max_length=120, verbose_name="имя в адресе обновлений",
                                   help_text="Если программа проверяет обновления по другому имени, чем адрес продукта на сайте, например /downloads/diskforge-commercial/updates.json. Пусто — как у адреса продукта."),
        ),
        migrations.AddField(
            model_name="product",
            name="update_manifest_at",
            field=models.DateTimeField(blank=True, null=True, verbose_name="манифест загружен"),
        ),
    ]
