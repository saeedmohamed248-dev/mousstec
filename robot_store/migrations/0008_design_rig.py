"""🎭 الديزاين يبقى «روبوت حي» في التجربة (العيون بتنوّر والراس بتلف) — والكلاسيك بيبدأ بيه."""
from django.db import migrations, models


def classic_rig(apps, schema_editor):
    D = apps.get_model('robot_store', 'RobotDesign')
    D.objects.filter(name='موس الكلاسيك', rig='').update(rig='mouss-classic')


class Migration(migrations.Migration):

    dependencies = [
        ("robot_store", "0007_seed_addons"),
    ]

    operations = [
        migrations.AddField(
            model_name="robotdesign",
            name="rig",
            field=models.CharField(
                blank=True,
                choices=[
                    ("", "من غير حركة (صورة الراس بتلف كلها)"),
                    ("mouss-classic", "موس الكلاسيك"),
                ],
                help_text="ديزاين متقطّع طبقات: العيون بتنوّر وترمش وتبص والراس بتلف لوحدها — لو اخترته مش محتاج صورة الراس",
                max_length=30,
                verbose_name="الروبوت الحي في التجربة",
            ),
        ),
        migrations.RunPython(classic_rig, migrations.RunPython.noop),
    ]
