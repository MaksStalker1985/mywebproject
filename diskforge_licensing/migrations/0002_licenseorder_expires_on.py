from django.db import migrations, models

class Migration(migrations.Migration):
    dependencies = [("diskforge_licensing", "0001_initial")]
    operations = [migrations.AddField(
        model_name="licenseorder", name="expires_on",
        field=models.DateField(blank=True, null=True,
            verbose_name="Срок действия лицензии до (UTC, включительно)",
            help_text="Пусто: бессрочное использование. Временные лицензии требуют DiskForge 2.2.8 или новее. Это отдельное условие от срока обновлений."),
    )]
