import uuid

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ('clients', '0137_requestquestion'),
    ]

    operations = [
        migrations.CreateModel(
            name='CatalogOrder',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('order_code', models.UUIDField(default=uuid.uuid4, editable=False, unique=True)),
                ('name', models.CharField(max_length=120, verbose_name='الاسم')),
                ('phone', models.CharField(max_length=30, verbose_name='الموبايل')),
                ('governorate', models.CharField(max_length=40, verbose_name='المحافظة')),
                ('address', models.CharField(max_length=300, verbose_name='العنوان')),
                ('notes', models.TextField(blank=True, verbose_name='ملاحظات العميل')),
                ('lines', models.JSONField(default=list, verbose_name='المنتجات')),
                ('total', models.DecimalField(decimal_places=2, max_digits=12, verbose_name='الإجمالي')),
                ('payment_method', models.CharField(choices=[('instapay', 'إنستاباي'), ('vodafone_cash', 'فودافون كاش')], default='instapay', max_length=20, verbose_name='طريقة الدفع')),
                ('attachment', models.FileField(blank=True, null=True, upload_to='catalog/orders/')),
                ('sender_phone', models.CharField(blank=True, max_length=30, verbose_name='المحوّل منه')),
                ('txn_reference', models.CharField(blank=True, max_length=120, verbose_name='رقم العملية')),
                ('receipt', models.FileField(blank=True, null=True, upload_to='catalog/orders/receipts/', verbose_name='سكرين التحويل')),
                ('receipt_at', models.DateTimeField(blank=True, null=True)),
                ('status', models.CharField(choices=[('awaiting_payment', 'مستني الدفع'), ('payment_check', 'مستني مراجعة التحويل'), ('paid', 'الفلوس وصلت'), ('in_production', 'بيتطبع'), ('shipped', 'اتشحن'), ('done', 'اتسلّم'), ('cancelled', 'ملغي')], db_index=True, default='awaiting_payment', max_length=20)),
                ('paid_confirmed_at', models.DateTimeField(blank=True, null=True)),
                ('is_test', models.BooleanField(db_index=True, default=False, verbose_name='طلب تجربة')),
                ('admin_notes', models.TextField(blank=True)),
                ('ip_address', models.GenericIPAddressField(blank=True, null=True)),
                ('notified_email', models.BooleanField(blank=True, null=True)),
                ('notified_whatsapp', models.BooleanField(blank=True, null=True)),
                ('created_at', models.DateTimeField(auto_now_add=True, db_index=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('customer', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='catalog_orders', to='clients.marketplacecustomer')),
                ('paid_confirmed_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                ('store', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='orders', to='clients.catalogstore')),
            ],
            options={
                'verbose_name': 'طلب شراء من الكتالوج',
                'verbose_name_plural': '🛒 طلبات شراء الكتالوج',
                'ordering': ['-created_at'],
            },
        ),
    ]
