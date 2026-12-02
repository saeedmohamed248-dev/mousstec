"""📝 «مخ الفهم» بيملى فورم الصنف: الخانات اللي اتقالت في الجملة بتتحفظ مع الفهم (وبتتعلم)."""
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("robot", "0023_robot_voice_bank"),
    ]

    operations = [
        migrations.AddField(
            model_name="robotunderstanding",
            name="fields",
            field=models.JSONField(blank=True, default=dict),
        ),
    ]
