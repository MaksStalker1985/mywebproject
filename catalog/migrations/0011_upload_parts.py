from django.conf import settings
from django.db import migrations, models


def fill_parts(apps, schema_editor):
    """Незавершённые загрузки старого формата шли строго по порядку: принято received байт подряд."""
    Upload = apps.get_model("catalog", "Upload")
    chunk = settings.UPLOAD_CHUNK_SIZE
    for upload in Upload.objects.all():
        done = upload.size // chunk if upload.received >= upload.size else upload.received // chunk
        parts = list(range(-(-upload.size // chunk))) if upload.received >= upload.size else list(range(done))
        received = upload.size if upload.received >= upload.size else done * chunk
        Upload.objects.filter(pk=upload.pk).update(chunk_size=chunk, parts=parts, received=received)


class Migration(migrations.Migration):

    dependencies = [
        ("catalog", "0010_demo_and_shareware"),
    ]

    operations = [
        migrations.AddField(
            model_name="upload",
            name="chunk_size",
            field=models.PositiveIntegerField(default=0),
        ),
        migrations.AddField(
            model_name="upload",
            name="parts",
            field=models.JSONField(blank=True, default=list),
        ),
        migrations.RunPython(fill_parts, migrations.RunPython.noop),
    ]
