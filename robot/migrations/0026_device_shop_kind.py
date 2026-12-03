"""🏪 «نوع المحل»: الروبوت بيتباع لأي محل — تعليماته وبنود الصنف حسب النوع."""
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("robot", "0025_understanding_model_source"),
    ]

    operations = [
        migrations.AddField(
            model_name="robotdevice",
            name="shop_kind",
            field=models.CharField(
                choices=[("car_parts", "قطع غيار سيارات"), ("supermarket", "سوبر ماركت"), ("pharmacy", "صيدلية"),
                         ("electronics", "إلكترونيات وموبايلات"), ("clothing", "ملابس"), ("general", "محل")],
                default="car_parts", max_length=20, verbose_name="نوع المحل"),
        ),
        migrations.AddField(
            model_name="robotdevice",
            name="shop_brands",
            field=models.CharField(blank=True, default="", help_text="مثلاً: BMW و MINI، أو هيونداي وكيا",
                                   max_length=120, verbose_name="الماركات أو الأصناف"),
        ),
    ]
