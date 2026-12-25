# -*- coding: utf-8 -*-
"""👥 تحذير «العميل ده موجود بالفعل» — تحذير بيتعدّى بتأكيد، مش منع.

🐛 المشكلة: مفيش أي حاجة بتحذّر لما نفس العميل يتكتب مرتين. في محل حقيقي
فيه سجلين لنفس الاسم برقمين مختلفين الشكل (01091111640 و +20 12 20341370)
— الفرق في شكل الرقم هو اللي خلّى التكرار يعدّي.

الاختبارات دي بتقفل ثلاث حاجات:
1. التطابق بيحصل على الرقم المطبَّع وعلى الاسم المطبَّع، مش على النص الحرفي.
2. في شاشة العملاء: الحفظ بيتوقف بتحذير بيسمّي العميل الموجود، ومابيتمش
   غير لما الشخص يعلّم على «أعرف وكمّل».
3. مفيش أي سجل قديم بيتعدّل أو بيتحذف.
"""
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import override_settings

from inventory.tests.base import ERPTenantTestCase
from printing.customer_dedupe import duplicate_customers, normalize_name, normalize_phone
from printing.models import PrintCustomer

User = get_user_model()


@override_settings(ALLOWED_HOSTS=['*'])
class CustomerDuplicateTests(ERPTenantTestCase):

    def setUp(self):
        super().setUp()
        self.user = User.objects.create_user(username='cust@test.local', password='x')
        self.existing = PrintCustomer.objects.create(name='نادر فصيح', phone='01091111640',
                                                     opening_balance=Decimal('0'))

    def test_phone_normalisation_matches_the_two_live_formats(self):
        self.assertEqual(normalize_phone('01091111640'), '201091111640')
        self.assertEqual(normalize_phone('+20 12 20341370'), '201220341370')
        self.assertEqual(normalize_phone('0100 000 0000'), '201000000000')

    def test_name_normalisation_ignores_extra_spaces_and_case(self):
        self.assertEqual(normalize_name('  نادر   فصيح '), normalize_name('نادر فصيح'))
        self.assertEqual(normalize_name('Ahmed  Ali'), normalize_name('ahmed ali'))

    def test_same_phone_in_another_format_is_found(self):
        matches = duplicate_customers(name='اسم مختلف', phone='+20 109 111 1640')
        self.assertEqual([c.pk for c in matches], [self.existing.pk])

    def test_same_name_is_found_even_with_a_different_number(self):
        matches = duplicate_customers(name='نادر  فصيح', phone='01220341370')
        self.assertEqual([c.pk for c in matches], [self.existing.pk])

    def test_a_genuinely_new_customer_matches_nothing(self):
        self.assertFalse(duplicate_customers(name='عميل جديد', phone='01555555555').exists())

    def test_editing_the_same_record_does_not_flag_itself(self):
        self.assertFalse(
            duplicate_customers(name='نادر فصيح', phone='01091111640',
                                exclude_pk=self.existing.pk).exists())

    # ── شاشة العملاء: التحذير والتأكيد ─────────────────────────────────
    @staticmethod
    def _payload(**over):
        data = {'name': 'نادر فصيح', 'phone': '01111111111', 'credit_limit': '0',
                'opening_balance': '0', 'opening_date': '2026-12-23'}
        data.update(over)
        return data

    def _admin_form(self, data, instance=None):
        from printing.admin.customers import PrintCustomerAdminForm
        return PrintCustomerAdminForm(data=data, instance=instance)

    def test_saving_a_duplicate_stops_with_a_warning_that_names_the_existing_one(self):
        form = self._admin_form(self._payload(phone='01111111111'))
        self.assertFalse(form.is_valid())
        msg = ' '.join(form.errors.get('__all__', []))
        self.assertIn('مسجّل بالفعل', msg)
        self.assertIn('نادر فصيح', msg)
        self.assertIn('01091111640', msg)

    def test_confirming_the_duplicate_lets_it_save(self):
        form = self._admin_form(self._payload(phone='01111111111', confirm_duplicate='on'))
        self.assertTrue(form.is_valid(), form.errors)

    def test_existing_record_is_untouched_by_the_warning(self):
        before = (self.existing.pk, self.existing.name, self.existing.phone)
        self._admin_form(self._payload(phone='01091111640')).is_valid()
        self.existing.refresh_from_db()
        self.assertEqual((self.existing.pk, self.existing.name, self.existing.phone), before)
        self.assertEqual(PrintCustomer.objects.count(), 1)

    def test_confirm_box_is_hidden_until_a_duplicate_is_actually_detected(self):
        from django import forms as _forms
        from printing.admin.customers import PrintCustomerAdminForm
        # الحقل بيفضل في الفورم (شيله بيكسر صفحة العميل في الأدمن) لكن مخفي
        self.assertIsInstance(PrintCustomerAdminForm().fields['confirm_duplicate'].widget, _forms.HiddenInput)
        self.assertNotIsInstance(PrintCustomerAdminForm(data={}).fields['confirm_duplicate'].widget, _forms.HiddenInput)
