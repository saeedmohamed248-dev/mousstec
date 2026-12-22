"""🚚 بند ١٤ عند Instinct: بيانات التسليم على الأوردر."""
from django.contrib.auth import get_user_model
from django.db import connection
from django.test import Client, override_settings

from inventory.tests.base import ERPTenantTestCase

User = get_user_model()


@override_settings(ALLOWED_HOSTS=['*'])
class OrderDeliveryDetailsTests(ERPTenantTestCase):
    """بند ١٤: التسليم كان «اتسلّم؟» بس — دلوقتي طريقة وعنوان ومندوب ورقم شحنة ومين استلم."""

    def test_delivery_details_show_on_invoice_and_receiver_is_saved(self):
        from printing.models import PrintCustomer, PrintOrder
        from printing.quick_invoice import create_quick_invoice
        connection.set_tenant(self.tenant)
        type(self.tenant).objects.filter(pk=self.tenant.pk).update(industry='printing')
        boss = User.objects.create_superuser('dlv_boss', 'dv@x.com', 'x')
        c = Client()
        c.force_login(boss)
        cust = PrintCustomer.objects.create(name='شركة الندى', phone='01011112222')
        order, _w = create_quick_invoice(user=boss, lines=[('بنر', '1', '500')], customer_id=cust.pk, delivered=False)
        PrintOrder.objects.filter(pk=order.pk).update(
            delivery_method='courier', delivery_address='١٢ شارع التحرير، الدقي', courier_name='بوسطة',
            tracking_number='BS-998877', delivery_contact='أحمد — 01022223333')
        page = c.get(f'/printing/order/{order.pk}/invoice/', HTTP_HOST=self.domain.domain)
        for text in ('شركة شحن', 'بوسطة', 'BS-998877', 'الدقي', 'أحمد — 01022223333', 'name="received_by"'):
            self.assertContains(page, text)
        c.post(f'/printing/order/{order.pk}/deliver/', {'received_by': 'أحمد السيد'}, HTTP_HOST=self.domain.domain)
        order.refresh_from_db()
        self.assertEqual((order.status, order.received_by), ('delivered', 'أحمد السيد'))
        page = c.get(f'/printing/order/{order.pk}/invoice/', HTTP_HOST=self.domain.domain)
        self.assertContains(page, 'أحمد السيد')
        admin_page = c.get(f'/secure-portal/printing/printorder/{order.pk}/change/', HTTP_HOST=self.domain.domain)
        self.assertContains(admin_page, 'name="tracking_number"')
