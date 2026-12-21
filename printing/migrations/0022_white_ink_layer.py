from decimal import Decimal

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("printing", "0021_roll_stock_counter"),
    ]

    operations = [
        migrations.AddField(
            model_name="machineprofile",
            name="ink_white_cost_per_ml",
            field=models.DecimalField(
                blank=True,
                decimal_places=4,
                default=None,
                help_text="سيبها فاضية لو الماكينة مش بتستخدم حبر أبيض — الأبيض بيتحسب بس للمهمات اللي عليها «طبقة أبيض».",
                max_digits=8,
                null=True,
                verbose_name="تكلفة حبر الأبيض (ج.م/مل)",
            ),
        ),
        migrations.AddField(
            model_name="machineprofile",
            name="ink_white_ml_per_m2",
            field=models.DecimalField(
                blank=True,
                decimal_places=2,
                default=None,
                help_text="كام مل حبر أبيض بتصرفه على متر مربع لما الأبيض يغطي الشغل كله — الحسبة بتاخده على مساحة المهمة.",
                max_digits=10,
                null=True,
                verbose_name="استهلاك الأبيض عند تغطية 100% (مل/م²)",
            ),
        ),
        migrations.AddField(
            model_name="machineprofile",
            name="white_ink_sell_per_ml",
            field=models.DecimalField(
                blank=True,
                decimal_places=4,
                default=None,
                help_text="اللي بتاخده من العميل على مل الأبيض — بيتضاف على سعر المهمة اللي عليها «طبقة أبيض». فاضي = الأبيض بيتحسب في التكلفة بس، والسعر زي ما هو.",
                max_digits=8,
                null=True,
                verbose_name="سعر بيع مل الأبيض (ج.م/مل)",
            ),
        ),
        migrations.AddField(
            model_name="printjob",
            name="needs_white_layer",
            field=models.BooleanField(
                default=False,
                help_text="علّم هنا لو الشغل محتاج حبر أبيض تحت الألوان — بيتحسب على مساحة المهمة.",
                verbose_name="طبقة أبيض (أندر بيس)",
            ),
        ),
        migrations.AddField(
            model_name="printjob",
            name="ink_white_ml",
            field=models.DecimalField(
                decimal_places=2,
                default=Decimal("0"),
                editable=False,
                help_text="بيتحسب لوحده من مساحة المهمة × استهلاك الأبيض في ملف الماكينة، وبيتحدّث مع كل حفظ.",
                max_digits=10,
                verbose_name="حبر الأبيض المحسوب (مل)",
            ),
        ),
        migrations.AddField(
            model_name="printjob",
            name="white_ink_charge",
            field=models.DecimalField(
                decimal_places=2,
                default=Decimal("0"),
                editable=False,
                help_text="مل الأبيض × سعر بيع المل في ملف الماكينة — بتتضاف على سعر المهمة، وبتتحدّث مع كل حفظ.",
                max_digits=12,
                verbose_name="قيمة طبقة الأبيض على السعر",
            ),
        ),
    ]
