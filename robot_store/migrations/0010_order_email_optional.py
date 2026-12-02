"""📧 إيميل طلب الروبوت بقى اختياري (الموبايل كفاية — التأكيد بالتليفون/واتساب)."""
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("robot_store", "0009_trial_details"),
    ]

    operations = [
        migrations.AlterField(
            model_name="robotorder",
            name="email",
            field=models.EmailField(blank=True, max_length=254, verbose_name="الإيميل"),
        ),
    ]
