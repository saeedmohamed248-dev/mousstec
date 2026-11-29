"""🎟️ إضافات موس الثلاثة + الديزاين الأساسي + «ابني روبوتك» لموس.

الوصف مكتوب على قد اللي الروبوت بيعمله فعلاً (robot/README.md) — وكل حاجة بتتعدّل من السوبر أدمن.
"""
from django.db import migrations

ADDONS = [
    ('workshop', 'الورشة', 'Workshop', 'fas fa-screwdriver-wrench', 1,
     'بيشرح كود العطل اللي جهاز الكشف طلّعه (زي P0301): معناه وأسبابه وخطوات الكشف والقطع المحتملة، '
     'وبيتكلم كأسطى في الكهربا وأماكن القطع والفيش.',
     'Explains the fault code your scan tool reads (e.g. P0301): meaning, causes, test steps and likely parts — '
     'and talks wiring, part locations and connectors like a master technician.'),
    ('live', 'لايف فيسبوك', 'Facebook Live', 'fab fa-facebook', 2,
     'افتح لايف على صفحة المحل وموس يرد على التعليقات تحت التعليق وبصوته، بالسعر من المخزون. محتاج ربط صفحة المحل.',
     'Go live on your shop page and Mouss answers comments under each comment and out loud, with prices from your '
     'stock. Needs your shop page connected.'),
    ('companion', 'الونس', 'Companion', 'fas fa-mug-hot', 3,
     'دردشة ونقاش في أي موضوع — كورة، أخبار، رأيه في عربية — وتشغيل محطات راديو من النت.',
     'Chat and discussion on any topic — football, news, opinions on a car — and radio stations from the internet.'),
]


def seed(apps, schema_editor):
    A = apps.get_model('robot_store', 'RobotAddon')
    D = apps.get_model('robot_store', 'RobotDesign')
    P = apps.get_model('robot_store', 'RobotProduct')
    for key, name, name_en, icon, order, desc, desc_en in ADDONS:
        A.objects.get_or_create(key=key, defaults=dict(name=name, name_en=name_en, icon=icon, sort_order=order,
                                                       description=desc, description_en=desc_en))
    if not D.objects.exists():
        D.objects.create(name='موس الكلاسيك', name_en='Mouss Classic', sort_order=1,
                         description='الشكل اللي في الصور — الراس بتلف ناحية اللي بيتكلم.',
                         description_en='The look in the pictures — the head turns toward whoever is talking.')
    P.objects.filter(slug='mouss').update(has_builder=True)


class Migration(migrations.Migration):
    dependencies = [('robot_store', '0006_plans_designs_trial')]
    operations = [migrations.RunPython(seed, migrations.RunPython.noop)]
