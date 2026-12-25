# -*- coding: utf-8 -*-
"""📦 سبب «رصيد افتتاحي» في تسوية المخزن.

تغيير choices بس: مفيش عمود جديد ومفيش صف قديم اتغيّر معناه. التسويات
الموجودة (جرد/تالف/أخرى) بتفضل زي ما هي، وقيدها في الدفتر زي ما هو.
"""
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("printing", "0027_quote_line_price_rule_tax"),
    ]

    operations = [
        migrations.AlterField(
            model_name="printstockadjustment",
            name="reason",
            field=models.CharField(
                choices=[
                    ("count", "جرد — فرق عدّ"),
                    ("damage", "تالف / هالك"),
                    ("opening", "رصيد افتتاحي — كمية أول المدة"),
                    ("other", "أخرى"),
                ],
                default="count",
                max_length=10,
                verbose_name="السبب",
            ),
        ),
    ]
