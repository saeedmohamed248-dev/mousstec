"""🎯 التحكم الكامل من السوبر أدمن: زرار التجربة، الإيميل الاختياري، زرار الموبايل،
وأقسام جديدة (فيديو، ضمان وخدمة، حاسبة توفير، آراء العملاء) + عناوين حسب الإعلان (?for=)."""
from django.db import migrations, models

OLD_ORDER = 'lineup,compare,howto,business,faq'
NEW_ORDER = 'lineup,video,reviews,calc,trust,compare,howto,business,faq'


def new_sections_in_place(apps, schema_editor):
    """اللي ماغيّرش الترتيب الأصلي ياخد الجديد (الأقسام الجديدة في مكانها مش بعد الأسئلة)."""
    S = apps.get_model('robot_store', 'RobotStoreSettings')
    S.objects.filter(section_order=OLD_ORDER).update(section_order=NEW_ORDER)


class Migration(migrations.Migration):

    dependencies = [
        ("robot_store", "0010_order_email_optional"),
    ]

    operations = [
        migrations.AlterField(
            model_name="robotstoresettings", name="section_order",
            field=models.CharField(default=NEW_ORDER, max_length=120, verbose_name="ترتيب الأقسام"),
        ),
        migrations.AddField(
            model_name="robotstoresettings", name='hero_trial_first',
            field=models.BooleanField(verbose_name='زرار التجربة هو الأول في أول الصفحة', default=True, help_text='«كلّم موس بصوتك» يبقى الزرار الأساسي والحجز التاني (لو التجربة أونلاين شغالة)'),
        ),
        migrations.AddField(
            model_name="robotstoresettings", name='hero_trial_cta',
            field=models.CharField(verbose_name='كلام زرار التجربة', max_length=80, default='كلّم موس بصوتك دلوقتي — ببلاش'),
        ),
        migrations.AddField(
            model_name="robotstoresettings", name='hero_trial_cta_en',
            field=models.CharField(max_length=80, blank=True, default='Talk to Mouss now — free'),
        ),
        migrations.AddField(
            model_name="robotstoresettings", name='require_email',
            field=models.BooleanField(verbose_name='الإيميل إجباري في فورم الطلب', default=False, help_text='مقفول = الموبايل كفاية (أحسن لإعلانات فيسبوك) — ولو كتب إيميل بيوصله التأكيد'),
        ),
        migrations.AddField(
            model_name="robotstoresettings", name='show_mobile_bar',
            field=models.BooleanField(verbose_name='زرار طلب ثابت تحت على الموبايل', default=True),
        ),
        migrations.AddField(
            model_name="robotstoresettings", name='show_video',
            field=models.BooleanField(verbose_name='اعرض قسم الفيديو', default=False),
        ),
        migrations.AddField(
            model_name="robotstoresettings", name='video_title',
            field=models.CharField(verbose_name='عنوان قسم الفيديو', max_length=120, default='شوف موس شغال'),
        ),
        migrations.AddField(
            model_name="robotstoresettings", name='video_title_en',
            field=models.CharField(max_length=120, blank=True, default='See Mouss at work'),
        ),
        migrations.AddField(
            model_name="robotstoresettings", name='video_url',
            field=models.URLField(verbose_name='فيديو يوتيوب للصفحة الرئيسية', blank=True, help_text='لينك يوتيوب عادي أو Shorts'),
        ),
        migrations.AddField(
            model_name="robotstoresettings", name='show_trust',
            field=models.BooleanField(verbose_name='اعرض قسم الضمان والخدمة', default=False, help_text='راجع النقط تحت (مدة الضمان وغيره) قبل ما تفعّله'),
        ),
        migrations.AddField(
            model_name="robotstoresettings", name='trust_title',
            field=models.CharField(verbose_name='عنوان قسم الضمان', max_length=120, default='معاك بعد ما تشتري'),
        ),
        migrations.AddField(
            model_name="robotstoresettings", name='trust_title_en',
            field=models.CharField(max_length=120, blank=True, default='With you after you buy'),
        ),
        migrations.AddField(
            model_name="robotstoresettings", name='trust_points',
            field=models.TextField(verbose_name='نقط الضمان والخدمة', blank=True, default='ضمان: على الروبوت وقطع غياره\nتركيب وتدريب: بنركّبه في محلك ونعلّم فريقك يشتغل عليه\nدعم على واتساب: رد في نفس اليوم\nتحديثات أوتوماتيك: مخ موس بيتحدّث لوحده من غير ما تعمل حاجة', help_text='سطر لكل نقطة: العنوان: الشرح (مثلاً «ضمان سنة: على الروبوت وقطع غياره»)'),
        ),
        migrations.AddField(
            model_name="robotstoresettings", name='trust_points_en',
            field=models.TextField(blank=True, default="Warranty: on the robot and its spare parts\nSetup & training: we install it in your shop and train your team\nWhatsApp support: same-day replies\nAutomatic updates: Mouss's brain updates itself"),
        ),
        migrations.AddField(
            model_name="robotstoresettings", name='show_calc',
            field=models.BooleanField(verbose_name='اعرض حاسبة التوفير', default=False),
        ),
        migrations.AddField(
            model_name="robotstoresettings", name='calc_title',
            field=models.CharField(verbose_name='عنوان الحاسبة', max_length=120, default='هتوفّر كام مع موس؟'),
        ),
        migrations.AddField(
            model_name="robotstoresettings", name='calc_title_en',
            field=models.CharField(max_length=120, blank=True, default='How much will Mouss save you?'),
        ),
        migrations.AddField(
            model_name="robotstoresettings", name='calc_intro',
            field=models.TextField(verbose_name='كلام تحت عنوان الحاسبة', blank=True, default='اكتب مرتب الموظف اللي موس هيشيل عنه الشغل، والحاسبة تقولك الفرق في الشهر والسنة.'),
        ),
        migrations.AddField(
            model_name="robotstoresettings", name='calc_intro_en',
            field=models.TextField(blank=True, default='Enter the salary of the staff member Mouss takes work off, and see the difference per month and year.'),
        ),
        migrations.AddField(
            model_name="robotstoresettings", name='calc_salary',
            field=models.PositiveIntegerField(verbose_name='المرتب اللي بيظهر في الحاسبة أول ما تفتح (ج.م)', default=6000),
        ),
        migrations.AddField(
            model_name="robotstoresettings", name='calc_months',
            field=models.PositiveSmallIntegerField(verbose_name='سعر الروبوت يتقسّم على كام شهر في الحسبة', default=24),
        ),
        migrations.AddField(
            model_name="robotstoresettings", name='calc_robot_monthly',
            field=models.DecimalField(verbose_name='تكلفة موس في الشهر للحسبة (ج.م)', max_digits=10, decimal_places=2, null=True, blank=True, help_text='فاضي = اشتراك موس الشهري + سعره مقسوم على الشهور'),
        ),
        migrations.AddField(
            model_name="robotstoresettings", name='show_reviews',
            field=models.BooleanField(verbose_name='اعرض آراء العملاء', default=True, help_text='القسم بيظهر بس لما يبقى فيه آراء ظاهرة (تبويب «آراء العملاء»)'),
        ),
        migrations.AddField(
            model_name="robotstoresettings", name='reviews_title',
            field=models.CharField(verbose_name='عنوان آراء العملاء', max_length=120, default='أصحاب محلات شغّالين بموس'),
        ),
        migrations.AddField(
            model_name="robotstoresettings", name='reviews_title_en',
            field=models.CharField(max_length=120, blank=True, default='Shop owners working with Mouss'),
        ),
        migrations.CreateModel(
            name="RobotTestimonial",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ('name', models.CharField(verbose_name='الاسم', max_length=120)),
                ('shop', models.CharField(verbose_name='المحل', max_length=150, blank=True)),
                ('shop_en', models.CharField(max_length=150, blank=True)),
                ('city', models.CharField(verbose_name='المدينة', max_length=80, blank=True)),
                ('quote', models.TextField(verbose_name='رأيه بكلامه')),
                ('quote_en', models.TextField(blank=True)),
                ('photo', models.ImageField(verbose_name='صورته أو صورة المحل', upload_to='robots/reviews/', blank=True)),
                ('video_url', models.URLField(verbose_name='فيديو يوتيوب (اختياري)', blank=True)),
                ('rating', models.PositiveSmallIntegerField(verbose_name='التقييم من ٥', default=5)),
                ('sort_order', models.PositiveIntegerField(verbose_name='الترتيب', default=0)),
                ('is_active', models.BooleanField(verbose_name='ظاهر', default=True)),
            ],
            options={"verbose_name": "رأي عميل", "verbose_name_plural": "💬 آراء عملاء الروبوت",
                     "ordering": ["sort_order", "pk"]},
        ),
        migrations.CreateModel(
            name="RobotAudience",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ('key', models.SlugField(verbose_name='المفتاح في اللينك', unique=True, help_text='اللينك بتاع الإعلان: mousstec.com/robots/?for=المفتاح — حروف إنجليزي وشرط بس')),
                ('label', models.CharField(verbose_name='اسم القطاع (ليك بس)', max_length=80)),
                ('hero_title', models.CharField(verbose_name='العنوان', max_length=160)),
                ('hero_title_en', models.CharField(max_length=160, blank=True)),
                ('hero_lede', models.TextField(verbose_name='الكلام تحت العنوان', blank=True)),
                ('hero_lede_en', models.TextField(blank=True)),
                ('is_active', models.BooleanField(verbose_name='شغال', default=True)),
            ],
            options={"verbose_name": "عنوان لقطاع", "verbose_name_plural": "🎯 عناوين حسب الإعلان",
                     "ordering": ["key"]},
        ),
        migrations.RunPython(new_sections_in_place, migrations.RunPython.noop),
    ]
