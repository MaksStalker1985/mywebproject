from django.db import migrations, models

class Migration(migrations.Migration):
    dependencies = [("diskforge_licensing", "0002_licenseorder_expires_on")]
    operations = [
        migrations.AlterField(model_name="licenseorder", name="edition", field=models.CharField(max_length=16, verbose_name="Редакция", choices=[("personal", "Personal"), ("technician", "Technician"), ("corporate", "Corporate")])),
        migrations.AddField(model_name="licenseorder", name="corporate_machines", field=models.TextField(blank=True, verbose_name="Разрешённые компьютеры Corporate", help_text="От 1 до 64 уникальных кодов оборудования, по одному на строку. Изменение списка требует перевыпуска лицензии.")),
    ]
