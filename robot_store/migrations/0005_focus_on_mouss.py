"""🎯 المتجر يركّز على «موس» اللي اتجرّب في المحل (قرار صاحب المنصة، نوفمبر 2026).

- موس: كل اللي بيعمله فعلاً على السيستم كله (بيع وفاتورة، مشتريات ومصاريف ومخزون بالصوت، جرد، حضور،
  لايف، ومن غير نت) — الوصف والمميزات بيتحدّثوا لو لسه بالنص الأولي.
- البيّاع والمراسل والمخزن ولايف بيتخفوا (فاضلين في السوبر أدمن).
- «موس ميني — قريباً»: كارت تسجيل اهتمام من غير وعود بمميزات، عشان نعرف الطلب على نسخة أرخص.
- نصوص الصفحة اللي كانت بتتكلم عن «عيلة» وواتساب بتتحدّث لو لسه زي ما هي.
"""
from django.db import migrations

OLD_LEDE = 'عيلة روبوتات من صنع Mouss Tec، متوصّلة بسيستم محلك'
NEW = {
    'hero_lede': ('موس روبوت من صنع Mouss Tec شغال على سيستم محلك كله: بيستقبل العميل ويرد بالسعر من المخزون، '
                  'بيعمل الفاتورة، بيسجّل المشتريات والمصاريف والجرد بالصوت، وبيكمّل شغل حتى لو النت فصل.'),
    'hero_lede_en': ('Mouss is a robot made by Mouss Tec that runs on your whole shop system: it greets customers and answers '
                     'with prices from your stock, makes the invoice, records purchases, expenses and stock counts by voice, '
                     'and keeps working when the internet is down.'),
    'hero_cta': 'احجز موس', 'hero_cta_en': 'Pre-order Mouss',
    'lineup_title': 'روبوتات موس', 'lineup_title_en': 'Mouss robots',
    'lineup_intro': 'موس الكامل متاح للحجز دلوقتي، ونسخة أصغر وأرخص جاية قريب.',
    'lineup_intro_en': 'The full Mouss is open for pre-order now, and a smaller, cheaper version is coming soon.',
    'business_body': 'سلاسل محلات، مطاعم، معارض، صيدليات — بنظبط موس على شغلك ونربطه بسيستم Mouss Tec.',
}
MOUSS_DESC = (
    'موس بيقف في المحل ويشتغل على سيستم Mouss Tec كله كأنه واحد من الفريق. بيستقبل العميل ويفتكره، '
    'بيرد بالسعر من المخزون، وبيعمل الفاتورة.\n'
    'والموظف يكلّمه بصوته: يسجّل مشتريات، يضيف مخزون، يسجّل مصروف، أو يجرد — كل واحد حسب صلاحيته. '
    'ولو النت فصل، بيكمّل ويرفع اللي عمله أول ما يرجع.'
)
MOUSS_DESC_EN = (
    'Mouss stands in your shop and works across the whole Mouss Tec system like one of the team. It greets customers and '
    'remembers them, answers with the price from your stock, and makes the invoice.\n'
    'Staff talk to it: record a purchase, add stock, log an expense, or count stock — each by their role. '
    'If the internet drops, it keeps working and syncs when it is back.'
)
MOUSS_FEATURES = (
    'بيستقبل العميل وبيفتكره بوشه أو رقمه\nبيرد بالسعر من المخزون (سعر القطاعي بس)\nبيعمل فاتورة البيع\n'
    'بيسجّل المشتريات والمصاريف وإضافة المخزون بالصوت — كل موظف حسب صلاحيته\nبيجرد ويستلم البضاعة بالصوت\n'
    '«أبلغك أول ما ييجي» للصنف الناقص\nبيطلب أسعار من الموردين لما صنف يقل\nبيسجّل حضور وانصراف الموظفين بالوش\n'
    'بيرد على تعليقات لايف فيسبوك\nبيكمّل شغل والنت فاصل ويرفع اللي عمله لما يرجع'
)
MOUSS_FEATURES_EN = (
    'Greets customers and remembers them by face or number\nAnswers with the retail price from your stock\n'
    'Makes the sales invoice\nRecords purchases, expenses and added stock by voice — each employee by role\n'
    'Counts and receives stock by voice\n"I\'ll tell you when it arrives" for missing items\n'
    'Asks suppliers for quotes when an item runs low\nClocks staff in and out by face\nAnswers Facebook Live comments\n'
    'Keeps working when the internet is down and syncs when it is back'
)


def focus(apps, schema_editor):
    S = apps.get_model('robot_store', 'RobotStoreSettings')
    P = apps.get_model('robot_store', 'RobotProduct')
    Cap = apps.get_model('robot_store', 'RobotCapability')
    F = apps.get_model('robot_store', 'RobotFAQ')

    s = S.objects.filter(pk=1).first()
    if s and (s.hero_lede or '').startswith(OLD_LEDE):
        for k, v in NEW.items():
            setattr(s, k, v)
        s.save()
    if s and 'وتبعت واتساب للعملاء والموردين' in (s.seo_description or ''):
        s.seo_description = ('موس روبوت من Mouss Tec بيشتغل في محلك: بيتكلم مصري، بيرد بالسعر من المخزون، بيعمل الفاتورة، '
                             'وبيسجّل المشتريات والمصاريف والجرد بالصوت. احجز أو اطلب عرض سعر.')
        s.seo_description_en = ('Mouss is a shop robot by Mouss Tec: it speaks Arabic, answers with prices from your stock, '
                                'makes the invoice and records purchases, expenses and stock counts by voice.')
        s.save()

    P.objects.filter(slug__in=['mouss-seller', 'mouss-messenger', 'mouss-stock', 'mouss-live']).update(is_active=False)

    mouss = P.objects.filter(slug='mouss').first()
    if mouss:
        if (mouss.description or '').startswith('موس بيقف في المحل ويشتغل كأنه واحد من الفريق'):
            mouss.description, mouss.description_en = MOUSS_DESC, MOUSS_DESC_EN
        if (mouss.features or '').startswith('بيستقبل العميل وبيفتكره بوشه أو رقمه\nبيرد بالسعر من المخزون (سعر القطاعي بس)\nبيعمل فاتورة البيع\nبيقول'):
            mouss.features, mouss.features_en = MOUSS_FEATURES, MOUSS_FEATURES_EN
        mouss.is_active = True
        mouss.is_featured = True
        mouss.save()
        cap, _new = Cap.objects.get_or_create(
            name='بيسجّل المشتريات والمصاريف والمخزون بالصوت',
            defaults={'name_en': 'Records purchases, expenses and stock by voice',
                      'icon': 'fas fa-file-invoice-dollar', 'sort_order': 4})
        mouss.capabilities.add(cap)

    if not P.objects.filter(slug='mouss-mini').exists():
        P.objects.create(
            slug='mouss-mini', name='موس ميني', name_en='Mouss Mini', accent='#3B82F6',
            status='coming_soon', sort_order=2, form_factor='robot', billing='monthly',
            tagline='نسخة أصغر وأرخص من موس باشتراك شهري — سجّل اهتمامك',
            tagline_en='A smaller, cheaper Mouss with a monthly subscription — register your interest',
            description=('بنجهّز نسخة أصغر من موس بسعر أقل واشتراك شهري. سجّل بياناتك من غير دفع، '
                         'وهنبلغك أول ما تبقى جاهزة وبالمميزات اللي هتبقى فيها بالظبط.'),
            description_en=('We are preparing a smaller Mouss at a lower price with a monthly subscription. Register with no '
                            'payment and we will tell you as soon as it is ready, with exactly what it will do.'),
        )

    F.objects.filter(question='إيه الفرق بين الروبوت والروبوت الرقمي؟').update(is_active=False)


class Migration(migrations.Migration):
    dependencies = [('robot_store', '0004_hide_internal_specs')]
    operations = [migrations.RunPython(focus, migrations.RunPython.noop)]
