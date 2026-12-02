"""🧾 بيانات اللي بيجرّب موس (اسمه وشركته ومحله ومجاله وعنوانه وموبايله) + إيميلات تجربة من غير كود."""
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("robot_store", "0008_design_rig"),
    ]

    operations = [
        migrations.AddField(
            model_name="robotstoresettings",
            name="demo_testers",
            field=models.TextField(
                blank=True, default="saeedmohamed248@gmail.com",
                help_text="إيميل في كل سطر — بيجرّب على طول من غير كود ولا بيانات ولا حد في اليوم (لك ولفريقك).",
                verbose_name="إيميلات تجربة من غير كود"),
        ),
        migrations.AddField(model_name="robottrial", name="full_name",
                            field=models.CharField(blank=True, max_length=120, verbose_name="الاسم")),
        migrations.AddField(model_name="robottrial", name="phone",
                            field=models.CharField(blank=True, max_length=30, verbose_name="الموبايل")),
        migrations.AddField(model_name="robottrial", name="company",
                            field=models.CharField(blank=True, max_length=150, verbose_name="الشركة")),
        migrations.AddField(model_name="robottrial", name="shop",
                            field=models.CharField(blank=True, max_length=150, verbose_name="المحل")),
        migrations.AddField(model_name="robottrial", name="field",
                            field=models.CharField(blank=True, max_length=120, verbose_name="المجال")),
        migrations.AddField(model_name="robottrial", name="city",
                            field=models.CharField(blank=True, max_length=80, verbose_name="المدينة")),
        migrations.AddField(model_name="robottrial", name="address",
                            field=models.CharField(blank=True, max_length=250, verbose_name="العنوان")),
        migrations.AddField(model_name="robottrial", name="details",
                            field=models.TextField(blank=True, verbose_name="تفاصيل")),
        migrations.AddField(model_name="robottrial", name="tester",
                            field=models.BooleanField(default=False, verbose_name="تجربة داخلية")),
    ]
