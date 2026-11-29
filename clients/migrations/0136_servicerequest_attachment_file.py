from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('clients', '0135_backfill_seller_governorate'),
    ]

    operations = [
        migrations.AddField(
            model_name='servicerequest',
            name='attachment_file',
            field=models.FileField(blank=True, null=True, upload_to='marketplace/requests/files/', verbose_name='ملف مرفق'),
        ),
    ]
