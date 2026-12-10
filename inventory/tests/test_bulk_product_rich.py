"""📦 إضافة أصناف بالجملة — صور لكل صنف + الحالة (جديد/استيراد) والضمان والموديلات والشاسيهات."""
import json
import tempfile
from io import BytesIO

from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection
from django.test import Client, override_settings
from django.urls import reverse

from inventory.models import Branch, Product, ProductImage

from .base import ERPTenantTestCase
from .factories import make_branch


def _jpeg(name, color):
    from PIL import Image
    buf = BytesIO()
    Image.new('RGB', (40, 40), color).save(buf, format='JPEG')
    return SimpleUploadedFile(name, buf.getvalue(), content_type='image/jpeg')


@override_settings(MEDIA_ROOT=tempfile.mkdtemp(), ALLOWED_HOSTS=['*'])
class BulkProductRichTests(ERPTenantTestCase):
    def setUp(self):
        connection.set_tenant(self.tenant)
        self.host = self.domain.domain
        self.branch = Branch.objects.first() or make_branch()
        self.boss, _ = User.objects.get_or_create(username='bp_boss', defaults=dict(is_staff=True, is_superuser=True))
        self.c = Client()
        self.c.force_login(self.boss)

    def test_multipart_rows_with_images_and_details(self):
        payload = {'branch_id': self.branch.id, 'items': [
            {'img_key': 'r1', 'part_number': 'BP-ANT-1', 'name': 'كفر أنتنا سقف', 'condition': 'used',
             'warranty_months': '3', 'car_model': '320i, 325i', 'chassis_compatibility': 'E90، E91',
             'car_year': '2005-2012', 'part_category': 'body', 'additional_part_numbers': '6913266, BP-ANT-1',
             'starting_qty': '2', 'retail_price': '500'},
            {'img_key': 'r2', 'auto_part_number': True, 'name': 'غطا تانك بنزين', 'condition': 'used'},
        ]}
        r = self.c.post(reverse('inventory:bulk_product_create'), {
            'payload': json.dumps(payload),
            'images_r1': [_jpeg('a.jpg', (200, 0, 0)), _jpeg('b.jpg', (0, 200, 0))],
            'images_r2': [_jpeg('c.jpg', (0, 0, 200))],
        }, HTTP_HOST=self.host)
        self.assertEqual(r.status_code, 200, r.content)

        p = Product.objects.get(part_number='BP-ANT-1')
        self.assertEqual(p.condition, 'used')
        self.assertEqual(p.warranty_months, 3)
        self.assertEqual(p.chassis_compatibility, ['E90', 'E91'])
        self.assertEqual(p.additional_part_numbers, ['6913266'])
        self.assertEqual(p.part_category, 'body')
        imgs = list(ProductImage.objects.filter(product=p).order_by('sort_order'))
        self.assertEqual([i.is_primary for i in imgs], [True, False])
        self.assertEqual(p.image.name, imgs[0].image.name)

        # صنف من غير بارت نمبر ⇒ رقم مؤقت IMP-
        tank = Product.objects.get(name='غطا تانك بنزين')
        self.assertTrue(tank.part_number.startswith('IMP-'))
        self.assertEqual(ProductImage.objects.filter(product=tank).count(), 1)

    def test_json_body_still_works(self):
        r = self.c.post(reverse('inventory:bulk_product_create'),
                        data=json.dumps({'items': [{'part_number': 'BP-JSON-1', 'name': 'x'}]}),
                        content_type='application/json', HTTP_HOST=self.host)
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(Product.objects.get(part_number='BP-JSON-1').condition, 'new')
