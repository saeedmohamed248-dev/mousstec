"""🔒 مواصفات «موس» الداخلية (المخ، الحواس، الربط، من غير نت) كانت ظاهرة للعامة في صفحة الروبوت.

ده سر صنعة — بنشيلها لو لسه زي ما المهاجرة 0002 حطتها (لو صاحب المنصة عدّلها بنفسه بنسيبها).
قسم «المواصفات» بيختفي من الصفحة لوحده لما الخانة تبقى فاضية.
"""
from django.db import migrations


def hide(apps, schema_editor):
    P = apps.get_model('robot_store', 'RobotProduct')
    for p in P.objects.filter(slug='mouss'):
        changed = []
        if (p.specs or '').startswith('المخ: كمبيوتر صغير «مخ موس»'):
            p.specs = ''
            changed.append('specs')
        if (p.specs_en or '').startswith('Brain: «Mouss brain» mini PC'):
            p.specs_en = ''
            changed.append('specs_en')
        if changed:
            p.save(update_fields=changed)


class Migration(migrations.Migration):
    dependencies = [('robot_store', '0003_design')]
    operations = [migrations.RunPython(hide, migrations.RunPython.noop)]
