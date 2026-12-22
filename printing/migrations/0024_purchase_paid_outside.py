from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('printing', '0023_ink_cost_units'),
    ]

    operations = [
        migrations.AlterField(
            model_name='materialpurchase',
            name='payment_terms',
            field=models.CharField(
                choices=[
                    ('cash', 'نقدي — يتصرف من الخزنة وقت الاستلام'),
                    ('credit', 'آجل — على حساب المورد'),
                    ('paid_outside', 'مدفوعة للمورد بالفعل — من بره النظام، مفيش حركة خزنة'),
                ],
                default='cash', max_length=12, verbose_name='طريقة الدفع'),
        ),
    ]
