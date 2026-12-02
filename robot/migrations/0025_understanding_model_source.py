"""🧠 «موديلنا» و«مسودة اتعلمها»: الفهم من غير جوجل بيتعد في صفحة تعلّم السمع."""
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("robot", "0024_understanding_fields"),
    ]

    operations = [
        migrations.AlterField(
            model_name="robotunderstanding",
            name="source",
            field=models.CharField(
                choices=[("gemini", "Gemini"), ("learned", "اتعلمها"), ("model", "موديلنا"),
                         ("plan", "مسودة اتعلمها")],
                default="gemini", max_length=10),
        ),
    ]
