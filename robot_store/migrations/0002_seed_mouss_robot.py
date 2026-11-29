"""🤖 أول روبوت في المتجر: روبوت Mouss Tec (يتعدّل كله من الأدمن)."""
from django.db import migrations

DESC = (
    "روبوت Mouss Tec بيقف في المحل يستقبل العملاء ويتكلم معاهم بالعربي.\n"
    "متوصّل بسيستم Mouss Tec: بيعرف المخزون والأسعار والمبيعات لحظة بلحظة، "
    "فيقدر يقول للعميل القطعة موجودة ولا لأ وسعرها كام، ويقول لصاحب المحل مبيعات النهارده."
)
DESC_EN = (
    "The Mouss Tec robot stands in your shop, greets customers and talks with them in Arabic.\n"
    "It is connected to the Mouss Tec system, so it knows stock, prices and sales in real time: "
    "it can tell a customer whether an item is in stock and what it costs, and tell the owner today's sales."
)


def seed(apps, schema_editor):
    RobotProduct = apps.get_model('robot_store', 'RobotProduct')
    if RobotProduct.objects.exists():
        return
    RobotProduct.objects.create(
        slug='mouss-robot', name='روبوت Mouss Tec', name_en='Mouss Tec Robot',
        tagline='بيستقبل عملاءك ويقرا بيانات محلك ويتكلم عربي',
        tagline_en='Greets your customers, reads your shop data, speaks Arabic',
        description=DESC, description_en=DESC_EN,
        category='retail', status='preorder', made_by_mousstec=True, is_featured=True,
        features='بيتكلم ويفهم عربي مصري\nبيقرا المخزون والأسعار من سيستم Mouss Tec\nبيقول مبيعات اليوم لصاحب المحل\nبيستقبل العميل ويوجّهه',
        features_en='Speaks and understands Egyptian Arabic\nReads stock and prices from the Mouss Tec system\nReports today\'s sales to the owner\nGreets and guides customers',
        demo_lines='أهلاً بيك! أقدر أساعدك في إيه؟\nفلتر الزيت لـ BMW F30 موجود — عندنا 4 قطع.\nمبيعات النهارده لحد دلوقتي 12,400 جنيه.\nالطلب بتاعك جاهز، اتفضل عند الكاشير.',
        demo_lines_en='Welcome! How can I help you?\nThe oil filter for the BMW F30 is in stock — we have 4.\nToday\'s sales so far: EGP 12,400.\nYour order is ready, please go to the cashier.',
    )


class Migration(migrations.Migration):
    dependencies = [('robot_store', '0001_initial')]
    operations = [migrations.RunPython(seed, migrations.RunPython.noop)]
