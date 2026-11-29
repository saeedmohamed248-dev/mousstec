import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('clients', '0136_servicerequest_attachment_file'),
    ]

    operations = [
        migrations.CreateModel(
            name='RequestQuestion',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('question', models.TextField(verbose_name='السؤال')),
                ('answer', models.TextField(blank=True, verbose_name='الإجابة')),
                ('created_at', models.DateTimeField(auto_now_add=True, db_index=True)),
                ('answered_at', models.DateTimeField(blank=True, null=True)),
                ('merchant', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name='request_questions', to='clients.client', verbose_name='الشركة')),
                ('seller', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name='request_questions', to='clients.marketseller', verbose_name='البائع')),
                ('service_request', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='questions', to='clients.servicerequest', verbose_name='الطلب')),
            ],
            options={
                'verbose_name': 'سؤال على طلب',
                'verbose_name_plural': '❓ أسئلة الشركات على الطلبات',
                'ordering': ['created_at'],
            },
        ),
    ]
