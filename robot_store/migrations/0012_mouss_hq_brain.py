"""🧠 مخ موس المركزي (MoussBrain) + 🏢 مخ كل شركة (TenantBrain) — التحكم في الروبوتات من السوبر أدمن."""
import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("clients", "0137_requestquestion"),
        ("robot_store", "0011_admin_controls"),
    ]

    operations = [
        migrations.CreateModel(
            name="MoussBrain",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("instructions", models.TextField(blank=True, help_text="بتتضاف لمخ كل روبوت في كل شركة: عروض، سياسات، حاجات ميقولهاش", verbose_name="تعليمات الإدارة لكل الروبوتات")),
                ("agent_model", models.CharField(blank=True, help_text="فاضي = الافتراضي (أقوى Gemini Flash شغال)", max_length=60, verbose_name="موديل المخ")),
                ("live_model", models.CharField(blank=True, max_length=60, verbose_name="موديل جيميناي لايف")),
                ("live_voice", models.CharField(blank=True, max_length=30, verbose_name="صوت جيميناي لايف")),
                ("exam_size", models.PositiveSmallIntegerField(default=60, verbose_name="جمل الامتحان كل ليلة لكل شركة")),
                ("ambassador", models.BooleanField(default=True, verbose_name="«موس سفيرنا» شغال")),
                ("ambassador_schema", models.CharField(blank=True, help_text="فاضي = المحل التجريبي بتاع «جرّب موس»", max_length=63, verbose_name="شركة روبوت السفير (schema)")),
                ("pitch", models.TextField(blank=True, help_text="عروض الشهر، مميزات تحب يركّز عليها، أي حاجة يقولها وهو بيقدّم الشركة", verbose_name="كلام السفير عن Mouss Tec")),
                ("updated_by", models.CharField(blank=True, max_length=150)),
                ("updated_at", models.DateTimeField(auto_now=True)),
            ],
            options={"verbose_name": "مخ موس المركزي", "verbose_name_plural": "🧠 مخ موس المركزي"},
        ),
        migrations.CreateModel(
            name="TenantBrain",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("brain_on", models.BooleanField(default=True, verbose_name="المخ شغال")),
                ("smart_hearing", models.BooleanField(blank=True, null=True, verbose_name="السمع الذكي")),
                ("live", models.BooleanField(blank=True, null=True, verbose_name="جيميناي لايف")),
                ("alerts", models.BooleanField(blank=True, null=True, verbose_name="التنبيهات كل ساعة")),
                ("learn", models.BooleanField(blank=True, null=True, verbose_name="التعلم من جيميناي لايف")),
                ("instructions", models.TextField(blank=True, verbose_name="تعليمات خاصة بالشركة دي")),
                ("note", models.CharField(blank=True, max_length=200, verbose_name="ملاحظة")),
                ("updated_by", models.CharField(blank=True, max_length=150)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("tenant", models.OneToOneField(on_delete=django.db.models.deletion.CASCADE, related_name="mouss_brain", to="clients.client", verbose_name="الشركة")),
            ],
            options={"verbose_name": "مخ شركة", "verbose_name_plural": "🏢 مخ كل شركة"},
        ),
    ]
