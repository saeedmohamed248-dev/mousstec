"""🛒 أداة list_fixit_orders: طلبات الموقع بس، بحالتها الصح، ومن غير أي تعديل."""
from django.db import connection
from django.test import override_settings

from claude_connector import tools
from inventory.models import Customer, SaleInvoice, SaleInvoiceItem
from inventory.tests.base import ERPTenantTestCase
from inventory.tests.factories import make_branch, make_product
from inventory.views.fixit_webhook import CANCEL_MARK


class FixitOrdersToolTests(ERPTenantTestCase):
    def setUp(self):
        connection.set_tenant(self.tenant)
        self.branch = make_branch(name='مدينة نصر')
        self.product = make_product(part_number='FXO-1', retail_price='1000.00')
        self.customer, _ = Customer.get_or_create_by_phone('01012345678', defaults={'name': 'عميل الموقع'})

    def _invoice(self, notes, channel='website'):
        inv = SaleInvoice.objects.create(invoice_type='sale', sales_channel=channel, status='quotation',
                                         customer=self.customer, branch=self.branch, notes=notes)
        SaleInvoiceItem.objects.create(invoice=inv, product=self.product, quantity=2, unit_price=1000)
        return inv

    def test_lists_only_site_orders_with_status(self):
        self._invoice('[FixIt ORD-1] طلب من الموقع الإلكتروني')
        self._invoice(f'{CANCEL_MARK}\n[FixIt ORD-2] طلب من الموقع الإلكتروني')
        self._invoice('فاتورة محل', channel='in_store')
        with override_settings(FIXIT_TENANT_SCHEMA=self.tenant.schema_name):
            out = tools.list_fixit_orders({'days': 7}, {})
        got = {o['order_number']: o for o in out['orders']}
        self.assertEqual(set(got), {'ORD-1', 'ORD-2'})
        self.assertEqual(got['ORD-1']['status'], 'draft')
        self.assertEqual(got['ORD-2']['status'], 'cancelled')
        self.assertEqual(got['ORD-1']['items'][0]['quantity'], 2)

    def test_missing_shop_is_a_clear_error(self):
        with override_settings(FIXIT_TENANT_SCHEMA='no_such_schema'):
            with self.assertRaises(tools.ToolError):
                tools.list_fixit_orders({}, {})
