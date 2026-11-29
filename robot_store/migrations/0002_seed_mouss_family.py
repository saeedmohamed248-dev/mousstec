"""🤖 أول محتوى للمتجر: إعدادات الصفحة + عيلة موس (5 روبوتات) + المميزات + الأسئلة.

كله من مميزات موس الحقيقية (robot/README.md) وبيتعدّل من /superadmin/robots/. الأسعار فاضية
(«السعر عند الطلب») لحد ما صاحب المنصة يحطها.
"""
from django.db import migrations

CAPS = [  # key, ar, en, icon
    ('talk', 'بيتكلم مصري وإنجليزي', 'Speaks Egyptian Arabic and English', 'fas fa-comments'),
    ('stock', 'بيعرف المخزون والأسعار من Mouss Tec', 'Knows your stock and prices from Mouss Tec', 'fas fa-boxes-stacked'),
    ('invoice', 'بيعمل فاتورة البيع', 'Makes the sales invoice', 'fas fa-receipt'),
    ('know', 'بيعرف العميل ويفتكره', 'Recognises and remembers customers', 'fas fa-face-smile'),
    ('restock', '«أبلغك أول ما ييجي» للصنف الناقص', '"I\'ll tell you when it arrives" for missing items', 'fas fa-bell'),
    ('wa', 'إشعارات واتساب للعملاء', 'WhatsApp notifications to customers', 'fab fa-whatsapp'),
    ('suppliers', 'بيطلب أسعار من الموردين لما الصنف يقل', 'Asks suppliers for quotes when stock runs low', 'fas fa-truck-fast'),
    ('stocktake', 'الجرد واستلام البضاعة بالصوت', 'Stock-take and receiving by voice', 'fas fa-clipboard-check'),
    ('attendance', 'حضور وانصراف الموظفين بالوش', 'Staff attendance by face', 'fas fa-user-clock'),
    ('fblive', 'بيرد على تعليقات لايف فيسبوك', 'Answers Facebook Live comments', 'fab fa-facebook'),
    ('offline', 'بيكمّل شغل والنت فاصل', 'Keeps working when the internet is down', 'fas fa-plug-circle-xmark'),
    ('cloud', 'من غير جهاز — شغال من السيستم', 'No device — runs from the system', 'fas fa-cloud'),
]

PRODUCTS = [
    dict(slug='mouss', name='موس', name_en='Mouss', accent='#FFB800', is_featured=True, sort_order=1,
         badge='الكامل', badge_en='Complete',
         tagline='روبوت المحل الكامل: بيبيع، بيستقبل، بيجرد، وبيتكلم مصري',
         tagline_en='The complete shop robot: sells, greets, counts stock and speaks Egyptian Arabic',
         description=('موس بيقف في المحل ويشتغل كأنه واحد من الفريق. بيستقبل العميل ويفتكره من الزيارة اللي فاتت، '
                      'بيرد على سؤاله بالسعر من المخزون، وبيعمل الفاتورة.\n'
                      'ولما المحل يهدى: بيجرد بالصوت، بيسجّل حضور الموظفين، ولما صنف يقرّب يخلص بيطلب أسعار من الموردين.'),
         description_en=('Mouss stands in your shop and works like one of the team. It greets customers and remembers their last visit, '
                         'answers with the price from your stock, and makes the invoice.\n'
                         'When the shop is quiet it counts stock by voice, clocks staff in and out, and asks suppliers for quotes when an item runs low.'),
         features='بيستقبل العميل وبيفتكره بوشه أو رقمه\nبيرد بالسعر من المخزون (سعر القطاعي بس)\nبيعمل فاتورة البيع\nبيقول «أبلغك أول ما ييجي» ويحفظ رقم العميل\nبيجرد ويستلم البضاعة بالصوت\nبيرد على تعليقات لايف فيسبوك',
         features_en='Greets customers and remembers them by face or number\nAnswers with the retail price from your stock\nMakes the sales invoice\nOffers "I\'ll tell you when it arrives" and keeps the number\nCounts and receives stock by voice\nAnswers Facebook Live comments',
         specs='المخ: كمبيوتر صغير «مخ موس»\nالحواس: كاميرا، ميكروفون، سماعة\nاللغة: عربي مصري وإنجليزي\nالربط: سيستم Mouss Tec (المخزون، الفواتير، الموظفين)\nمن غير نت: بيكمّل ويرفع اللي عمله لما النت يرجع',
         specs_en='Brain: «Mouss brain» mini PC\nSenses: camera, microphone, speaker\nLanguage: Egyptian Arabic and English\nConnected to: Mouss Tec (stock, invoices, staff)\nOffline: keeps working and syncs when the internet is back',
         demo_lines='أهلاً يا أستاذ كريم! نورت تاني.\nفلتر الزيت لـ BMW F30 موجود — عندنا 4 قطع.\nتحب أعملك الفاتورة؟\nمبيعات النهارده لحد دلوقتي 12,400 جنيه.',
         demo_lines_en='Welcome back, Mr. Karim!\nThe oil filter for the BMW F30 is in stock — we have 4.\nShall I make the invoice?\nToday\'s sales so far: EGP 12,400.',
         caps=['talk', 'stock', 'invoice', 'know', 'restock', 'suppliers', 'stocktake', 'attendance', 'fblive', 'offline']),
    dict(slug='mouss-seller', name='موس البيّاع', name_en='Mouss Seller', accent='#F97362', sort_order=2,
         tagline='بيبيع بس: بيرد على العميل بالسعر ويعمل الفاتورة',
         tagline_en='Just sells: answers customers with the price and makes the invoice',
         description=('لو محتاج روبوت للبيع وبس. موس البيّاع بيقف عند الكاونتر، يسأل العميل محتاج إيه، يرد بالسعر من المخزون، '
                      'ويقترح البديل لو الصنف مش موجود — ولو مفيش بديل بياخد رقمه ويبلغه أول ما ييجي.'),
         description_en=('For shops that just need selling. Mouss Seller stands at the counter, asks what the customer needs, answers with the price '
                         'from your stock, and suggests an alternative when an item is out — or takes their number and tells them when it arrives.'),
         features='بيسأل العميل ويفهمه بالعامية\nبيرد بالسعر من المخزون (القطاعي بس)\nبيقترح البديل الموجود\nبيعمل فاتورة البيع\nبياخد رقم العميل للصنف الناقص',
         features_en='Asks customers and understands colloquial Arabic\nAnswers with the retail price from stock\nSuggests an in-stock alternative\nMakes the sales invoice\nTakes the customer\'s number for missing items',
         demo_lines='أهلاً! بتدوّر على إيه؟\nطقم تيل الفرامل موجود — سعره 1,250 جنيه.\nالفانوس مش موجود دلوقتي، تحب أبلغك أول ما ييجي؟\nتمام، الفاتورة جاهزة عند الكاشير.',
         demo_lines_en='Hi! What are you looking for?\nThe brake pad set is in stock — EGP 1,250.\nThat headlight is out right now. Shall I tell you when it arrives?\nDone — your invoice is ready at the cashier.',
         caps=['talk', 'stock', 'invoice', 'know', 'restock', 'offline']),
    dict(slug='mouss-messenger', name='موس المراسل', name_en='Mouss Messenger', accent='#10B981', sort_order=3,
         form_factor='digital', billing='monthly', status='coming_soon',
         tagline='بيبعت واتساب للعملاء والموردين لوحده',
         tagline_en='Messages your customers and suppliers on WhatsApp by itself',
         description=('روبوت رقمي من غير جهاز، شغال من سيستم Mouss Tec. لما صنف العميل يوصل، أو فاتورته تجهز، بيبعتله على واتساب. '
                      'ولما صنف يقرّب يخلص، بيبعت للموردين يطلب أسعار.'),
         description_en=('A digital robot with no device, running from the Mouss Tec system. When a customer\'s item arrives or their invoice is ready, '
                         'it messages them on WhatsApp. When an item runs low, it asks your suppliers for quotes.'),
         features='«الصنف اللي سألت عليه وصل» للعميل\nالفاتورة للعميل على واتساب\nطلب أسعار للموردين لما الصنف يقل\nكل رسالة متسجّلة في السيستم',
         features_en='"The item you asked about has arrived" to the customer\nThe invoice to the customer on WhatsApp\nQuote requests to suppliers when stock runs low\nEvery message is logged in the system',
         demo_lines='أهلاً أستاذ كريم 👋 الفانوس اللي سألت عليه وصل.\nفاتورتك جاهزة — الإجمالي 1,250 جنيه.\nللمورد: محتاجين 10 فلتر زيت N47 — ابعت سعرك.',
         demo_lines_en='Hi Mr. Karim 👋 the headlight you asked about has arrived.\nYour invoice is ready — total EGP 1,250.\nTo supplier: we need 10 N47 oil filters — please send your price.',
         caps=['stock', 'restock', 'wa', 'suppliers', 'cloud']),
    dict(slug='mouss-stock', name='موس المخزن', name_en='Mouss Stock', accent='#3B82F6', sort_order=4,
         tagline='الجرد واستلام البضاعة بالصوت، وطلب الناقص من الموردين',
         tagline_en='Stock-take and receiving by voice, and reordering from suppliers',
         description=('للمخازن والفروع الكبيرة. تقول لموس «اجرد» وتمشي على الرفوف تقول الصنف والعدد، وهو يسجّل ويعمل التسوية. '
                      'وبيستلم البضاعة الجديدة بالصوت، وبيطلب أسعار من الموردين لما صنف يقل.'),
         description_en=('For warehouses and large branches. Say "count" and walk the shelves saying each item and quantity; Mouss records it and '
                         'prepares the adjustment. It receives new stock by voice and asks suppliers for quotes when an item runs low.'),
         features='جرد بالصوت صنف صنف\nاستلام البضاعة بالصوت\nطلب أسعار من الموردين للناقص\nحضور الموظفين بالوش',
         features_en='Item-by-item stock-take by voice\nReceiving stock by voice\nQuote requests to suppliers for low items\nStaff attendance by face',
         demo_lines='تمام، ابدأ الجرد — قولّي الصنف والعدد.\nفلتر هوا N20: سجّلت 12.\nفلتر الزيت قرّب يخلص — بعتّ طلب أسعار للموردين.',
         demo_lines_en='OK, start the count — tell me the item and quantity.\nAir filter N20: recorded 12.\nOil filters are running low — I sent a quote request to suppliers.',
         caps=['talk', 'stock', 'stocktake', 'suppliers', 'attendance', 'offline']),
    dict(slug='mouss-live', name='موس لايف', name_en='Mouss Live', accent='#8B5CF6', sort_order=5,
         tagline='بيرد على تعليقات لايف فيسبوك بصوته وبالسعر من المخزون',
         tagline_en='Answers Facebook Live comments out loud, with prices from your stock',
         description=('اعمل لايف على صفحة المحل وموس في الصورة. كل تعليق جديد بيقراه، ويرد عليه تحت التعليق وبصوته في اللايف، '
                      'بالسعر من المخزون — وبيتجاهل السبام والشتيمة.'),
         description_en=('Go live on your shop\'s page with Mouss in the picture. It reads each new comment and answers it under the comment and out loud '
                         'on the live, with the price from your stock — and ignores spam and insults.'),
         features='بيقرا تعليقات اللايف أول بأول\nبيرد تحت التعليق وبصوته في اللايف\nالأسعار من المخزون بس\nبيتجاهل السبام والشتيمة',
         features_en='Reads live comments as they come\nReplies under the comment and out loud on the live\nPrices only from your stock\nIgnores spam and insults',
         demo_lines='يا كريم، أيوه فانوس الـ F30 موجود وسعره 1,800 جنيه.\nيا منى، طقم الفرامل ده عندنا في الفرعين.\nيا أحمد، ابعتلنا رسالة على الصفحة ونحجزهولك.',
         demo_lines_en='Karim, yes — the F30 headlight is in stock at EGP 1,800.\nMona, that brake set is available in both branches.\nAhmed, send us a message on the page and we\'ll reserve it for you.',
         caps=['talk', 'stock', 'know', 'fblive']),
]

FAQS = [
    ('موس بيتكلم عربي؟', 'Does Mouss speak Arabic?',
     'أيوه، بيفهم وبيرد بالعربي المصري، وبيرد بالإنجليزي لو اتكلمت معاه إنجليزي.',
     'Yes, it understands and replies in Egyptian Arabic, and answers in English when spoken to in English.'),
    ('إيه الفرق بين الروبوت والروبوت الرقمي؟', 'What is the difference between a robot and a digital robot?',
     'الروبوت جهاز بيقف في المحل بكاميرا وميكروفون وسماعة. الرقمي (زي موس المراسل) من غير جهاز — شغال من سيستم Mouss Tec على واتساب.',
     'A robot is a device that stands in your shop with a camera, microphone and speaker. A digital robot (like Mouss Messenger) has no device — it runs from the Mouss Tec system over WhatsApp.'),
    ('لازم أكون مشترك في Mouss Tec؟', 'Do I need a Mouss Tec subscription?',
     'موس بياخد المخزون والأسعار والفواتير من سيستم Mouss Tec. لو شغال على سيستم تاني، اطلب عرض سعر ونشوف الربط.',
     'Mouss takes stock, prices and invoices from the Mouss Tec system. If you use another system, request a quote and we will look at the integration.'),
    ('إيه اللي بيحصل بعد ما أحجز؟', 'What happens after I pre-order?',
     'بيوصلك إيميل بتأكيد الحجز، وبنكلمك نأكد التفاصيل وميعاد التسليم.',
     'You get an email confirming the pre-order, and we call you to confirm the details and delivery date.'),
]


def seed(apps, schema_editor):
    S = apps.get_model('robot_store', 'RobotStoreSettings')
    Cap = apps.get_model('robot_store', 'RobotCapability')
    P = apps.get_model('robot_store', 'RobotProduct')
    F = apps.get_model('robot_store', 'RobotFAQ')
    S.objects.get_or_create(pk=1)
    if P.objects.exists():
        return
    caps = {}
    for i, (key, ar, en, icon) in enumerate(CAPS, start=1):
        caps[key] = Cap.objects.create(name=ar, name_en=en, icon=icon, sort_order=i)
    for d in PRODUCTS:
        d = dict(d)
        keys = d.pop('caps')
        p = P.objects.create(**d)
        p.capabilities.set([caps[k] for k in keys])
    for i, (q, qe, a, ae) in enumerate(FAQS, start=1):
        F.objects.create(question=q, question_en=qe, answer=a, answer_en=ae, sort_order=i)


class Migration(migrations.Migration):
    dependencies = [('robot_store', '0001_initial')]
    operations = [migrations.RunPython(seed, migrations.RunPython.noop)]
