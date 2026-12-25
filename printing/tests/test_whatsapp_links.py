"""📞 لينكات واتساب: دالة واحدة لكل الصفحات (بوابة العميل، عرض السعر، الفاتورة، السوق).

المشكلة اللي الملف ده بيحرسها: كل صفحة كانت بتبني لينك `wa.me` بطريقتها،
فنفس الرقم المخزّن كان بيطلع لينك شغّال في صفحة ومكسور في صفحة تانية
(أرقام عربية ٠١٢، أو 00 في الأول، أو رقم ١٠ خانات من غير كود دولة).
"""
from decimal import Decimal
from types import SimpleNamespace

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.db import connection
from django.test import Client, SimpleTestCase, override_settings
from django.urls import reverse

from erp_core.phone import wa_link, wa_number
from inventory.tests.base import ERPTenantTestCase
from printing.models import PriceQuotation, PrintCustomer, PrintTreasury, QuotationLine
from printing.quick_invoice import create_quick_invoice

User = get_user_model()
D = Decimal


class WaNumberTests(SimpleTestCase):
    """كل صيغة موجودة فعلاً في الداتا: تطلع رقم صالح أو تترفض، مش لينك مكسور."""

    def test_every_egyptian_mobile_format_gives_the_same_number(self):
        for raw in ('01001234567', '+201001234567', '201001234567', '0100 123 4567',
                    '0100-123-4567', '(010) 0123 4567', '+20 100 123 4567',
                    '00201001234567', '٠١٠٠١٢٣٤٥٦٧', '۰۱۰۰۱۲۳۴۵۶۷'):
            self.assertEqual(wa_number(raw), '201001234567', 'format %r' % raw)

    def test_ten_digit_and_landline_numbers_get_the_country_code(self):
        self.assertEqual(wa_number('0127766036'), '20127766036')     # رقم ١٠ خانات بيبدأ بصفر
        self.assertEqual(wa_number('1037841654'), '201037841654')     # رقم ١٠ خانات من غير صفر
        self.assertEqual(wa_number('1110024503'), '201110024503')
        self.assertEqual(wa_number('0223456789'), '20223456789')      # أرضي القاهرة

    def test_arabic_indic_tenant_numbers_are_read_correctly(self):
        # أرقام حقيقية متسجّلة بأرقام عربية عند شركات على المنصة
        self.assertEqual(wa_number('٠١٢٢٤٩٩٩٧٥٧'), '201224999757')
        self.assertEqual(wa_number('١١١١٣٣٤٢٣٦'), '201111334236')

    def test_unusable_numbers_are_rejected(self):
        for raw in ('', None, 'n/a', '0100', '12345', '0', '010012345678901234'):
            self.assertIsNone(wa_number(raw), 'input %r' % (raw,))

    def test_link_helper_returns_empty_string_when_the_number_is_bad(self):
        self.assertEqual(wa_link('n/a'), '')
        self.assertTrue(wa_link('01001234567').startswith('https://wa.me/201001234567'))


class MetaSenderUsesTheSameNumberTests(SimpleTestCase):
    """اللي بيتبعت لـ Meta لازم يتطابق مع اللي في اللينك."""

    def test_normalize_phone_matches_the_link_number(self):
        from clients.services.whatsapp_notify import normalize_phone
        for raw in ('01001234567', '+201001234567', '00201001234567', '0100 123 4567',
                    '٠١٢٢٤٩٩٩٧٥٧', '1110024503', 'n/a', ''):
            self.assertEqual(normalize_phone(raw), wa_number(raw), 'input %r' % (raw,))


@override_settings(ALLOWED_HOSTS=['*'])
class WaLinkSurfacesAgreeTests(ERPTenantTestCase):
    """نفس الرقم المخزّن ⇒ نفس اللينك في البوابة وعرض السعر والفاتورة والسوق."""

    PHONE = '٠١٢٢٤٩٩٩٧٥٧'          # أرقام عربية زي اللي متسجّلة فعلاً عند شركات
    EXPECTED = 'https://wa.me/201224999757'

    def setUp(self):
        super().setUp()
        connection.set_tenant(self.tenant)
        type(self.tenant).objects.filter(pk=self.tenant.pk).update(phone=self.PHONE, industry='printing')
        cache.clear()
        self.host = self.domain.domain
        self.boss = User.objects.create_superuser('wa_boss', 'wa@x.com', 'x')
        self.anon = Client()
        self.customer = PrintCustomer.objects.create(name='شركة الندى', phone=self.PHONE)
        self.quote = PriceQuotation.objects.create(customer=self.customer, title='عرض كروت', status='sent')
        QuotationLine.objects.create(quotation=self.quote, description='500 كارت', quantity=D('1'),
                                     unit_price=D('300'))
        self.quote.recalc_totals()
        treasury = PrintTreasury.objects.create(name='الخزنة')
        self.order, _w = create_quick_invoice(user=self.boss, lines=[('500 كارت', '1', '300')],
                                              customer_id=self.customer.pk, treasury=treasury)

    def _portal(self):
        token = self.customer.get_portal_token()
        r = self.anon.get(reverse('printing:customer_portal', args=[token]), HTTP_HOST=self.host)
        self.assertEqual(r.status_code, 200)
        return r.content.decode()

    def _quotation_page(self):
        r = self.anon.get(reverse('printing:quotation_public_view', args=[self.quote.share_token]),
                          HTTP_HOST=self.host)
        self.assertEqual(r.status_code, 200)
        return r.content.decode()

    def test_portal_quotation_invoice_and_marketplace_agree(self):
        self.assertIn(self.EXPECTED, self._portal())
        self.assertIn(self.EXPECTED, self._quotation_page())

        # كتلة التواصل في السوق (نفس الدالة اللي صفحة تفاصيل القطعة بتستخدمها)
        from clients.views.parts_marketplace_views.listings import _company_contact
        listing = SimpleNamespace(seller_tenant_id=1, seller_tenant=SimpleNamespace(phone=self.PHONE))
        self.assertEqual('https://wa.me/' + _company_contact(listing)['whatsapp'], self.EXPECTED)

        # الفاتورة (لينك الواتساب اللي الموظف بيبعته للعميل)
        from printing.views.finance import _invoice_whatsapp_url
        self.assertIn(self.EXPECTED, _invoice_whatsapp_url(self.order, 'مطبعة', None))

        # ومفتاح التطابق: كلهم = الدالة المشتركة
        self.assertEqual(wa_number(self.PHONE), '201224999757')

    def test_bad_shop_phone_shows_no_broken_link_and_no_error(self):
        type(self.tenant).objects.filter(pk=self.tenant.pk).update(phone='n/a')
        self.assertNotIn('wa.me', self._portal())
        self.assertNotIn('wa.me', self._quotation_page())

    def test_bad_customer_phone_hides_the_invoice_button(self):
        from printing.views.finance import _invoice_whatsapp_url
        PrintCustomer.objects.filter(pk=self.customer.pk).update(phone='', whatsapp='')
        self.order.refresh_from_db()
        self.assertEqual(_invoice_whatsapp_url(self.order, 'مطبعة', None), '')


@override_settings(ALLOWED_HOSTS=['*'])
class EmptyShopPhoneFallbackTests(ERPTenantTestCase):
    """مطبعة مالهاش رقم واتساب صالح: زرار المتجر بدل الواتساب، وبعده الإيميل، وبعده ولا حاجة."""

    def setUp(self):
        super().setUp()
        connection.set_tenant(self.tenant)
        type(self.tenant).objects.filter(pk=self.tenant.pk).update(phone='', industry='printing')
        cache.clear()
        self.host = self.domain.domain
        self.anon = Client()
        self.customer = PrintCustomer.objects.create(name='عميل', phone='01011112222')
        self.quote = PriceQuotation.objects.create(customer=self.customer, title='عرض', status='sent')
        QuotationLine.objects.create(quotation=self.quote, description='بند', quantity=D('1'),
                                     unit_price=D('10'))
        self.quote.recalc_totals()

    def _portal(self):
        return self.anon.get(reverse('printing:customer_portal', args=[self.customer.get_portal_token()]),
                             HTTP_HOST=self.host).content.decode()

    def _quote_page(self):
        return self.anon.get(reverse('printing:quotation_public_view', args=[self.quote.share_token]),
                             HTTP_HOST=self.host).content.decode()

    def _public_product(self):
        from printing.models import PrintPriceRule, PrintPriceTier
        rule = PrintPriceRule.objects.create(name='كارت', unit_label='كارت', min_quantity=100, is_public=True)
        PrintPriceTier.objects.create(rule=rule, min_qty=100, unit_price=D('1'))

    def test_shop_button_replaces_the_whatsapp_button(self):
        self._public_product()
        shop_url = reverse('printing:print_shop')
        portal = self._portal()
        self.assertNotIn('wa.me', portal)
        self.assertIn(shop_url, portal)
        page = self._quote_page()
        self.assertNotIn('wa.me', page)
        self.assertIn(shop_url, page)

    def test_email_is_the_fallback_when_there_is_no_shop(self):
        type(self.tenant).objects.filter(pk=self.tenant.pk).update(email='shop@example.com')
        portal = self._portal()
        self.assertNotIn('wa.me', portal)
        self.assertIn('mailto:shop@example.com', portal)

    def test_nothing_is_shown_when_there_is_no_phone_shop_or_email(self):
        # الشركة بتفضل موجودة بين الاختبارات، فبنصفّر الإيميل اللي حطه الاختبار اللي قبله
        type(self.tenant).objects.filter(pk=self.tenant.pk).update(email='')
        portal = self._portal()
        self.assertNotIn('wa.me', portal)
        self.assertNotIn('mailto:', portal)
