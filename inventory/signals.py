"""
📡 Inventory Signals — Thin dispatchers to the Service Layer.

Each signal handler does ONLY:
1. Guard condition (should this fire?)
2. Delegate to the appropriate service method

All business logic lives in inventory/services/*.py
"""

import logging
from django.db import connection, models, transaction
from django.db.models.signals import post_save, post_delete, pre_delete, pre_save
from django.dispatch import receiver

from .models import (
    Inventory, PurchaseInvoice, PurchaseInvoiceItem,
    SaleInvoice, SaleInvoiceItem, StockTransfer,
    FinancialTransaction, Product, ScrapDismantlingJob,
    SaleInvoiceServiceItem, CustomerFeedback,
)
from .services.invoice_service import InvoiceService
from .services.inventory_service import InventoryService
from .services.treasury_service import TreasuryService
from .services.audit_service import AuditService, AUDITED_MODELS
from django.utils.translation import gettext as _t

logger = logging.getLogger('mouss_tec_core')


# =====================================================================
# 🧮 1. Invoice Total Recalculation (unchanged — pure delegation)
# =====================================================================
@receiver(post_save, sender=PurchaseInvoiceItem)
@receiver(post_delete, sender=PurchaseInvoiceItem)
def update_purchase_invoice_total(sender, instance, **kwargs):
    if hasattr(instance, 'invoice') and instance.invoice:
        if not getattr(instance.invoice, '_skip_update_total', False):
            instance.invoice.update_total()


@receiver(post_save, sender=SaleInvoiceItem)
@receiver(post_delete, sender=SaleInvoiceItem)
def update_sale_invoice_total(sender, instance, **kwargs):
    if hasattr(instance, 'invoice') and instance.invoice:
        if not getattr(instance.invoice, '_skip_update_total', False):
            instance.invoice.update_total()


@receiver(post_save, sender=SaleInvoiceItem)
def accrue_salesperson_commission(sender, instance, created, **kwargs):
    """Credit the salesperson's commission for a line added to a sale that
    has already gone through (POS checkout posts the invoice before adding
    its lines).

    🛡️ Only fires on creation — the line is claimed once
    (``commission_accrued`` 0 → amount), so edits never re-credit it.

    🐛 [FIX]: العمولة كانت بتتحسب أول ما السطر يتعمل — حتى على عرض سعر
    مابيتباعش أبداً (البائع ياخد عمولة على عروض أسعار وهمية). دلوقتي عرض
    السعر بيستحق عمولته لما يتعتمد (execute_sale) وأمر الشغل لما يتحفظ.
    """
    if not created or not instance.salesperson_id:
        return
    invoice = SaleInvoice.objects.filter(pk=instance.invoice_id).only(
        'is_applied', 'is_return').first()
    if invoice is None or invoice.is_return or not invoice.is_applied:
        return
    InvoiceService.accrue_sales_commission(instance)


@receiver(post_delete, sender=SaleInvoiceItem)
def reverse_salesperson_commission_on_delete(sender, instance, **kwargs):
    """A deleted line takes its salesperson commission (or claw-back) with it."""
    amount = instance.commission_accrued or 0
    if not amount or not instance.salesperson_id:
        return
    from inventory.models import EmployeeProfile, JournalEntry
    from inventory.services.accounting_service import AccountingService
    EmployeeProfile.objects.filter(pk=instance.salesperson_id).update(
        commission_balance=models.F('commission_balance') - amount)
    try:
        AccountingService.unpost(
            JournalEntry.objects.filter(reference=f"SCOMM-{instance.pk}",
                                        reversal_of__isnull=True),
            reason=f"حذف سطر فاتورة #{instance.invoice_id} — عكس عمولة البائع")
    except Exception as exc:  # noqa: BLE001
        logger.warning("[COMMISSION] unpost on line delete failed: %s", exc)


@receiver(post_save, sender=SaleInvoiceServiceItem)
@receiver(post_delete, sender=SaleInvoiceServiceItem)
def auto_update_sale_service_invoice_total(sender, instance, **kwargs):
    if hasattr(instance, 'invoice') and instance.invoice:
        instance.invoice.update_total()


# =====================================================================
# ♻️ 2. Core Charge Refund → TreasuryService
# =====================================================================
@receiver(pre_save, sender=SaleInvoiceItem)
def handle_core_charge_return(sender, instance, **kwargs):
    if instance.pk:
        try:
            old_instance = SaleInvoiceItem.objects.get(pk=instance.pk)
            if not old_instance.is_core_returned and instance.is_core_returned:
                TreasuryService.process_core_refund(instance)
        except SaleInvoiceItem.DoesNotExist:
            pass
        except Exception as e:
            if hasattr(e, 'message_dict') or isinstance(e, Exception) and 'رصيد' in str(e):
                raise  # Re-raise ValidationError to show in admin
            logger.error("[CORE RETURN] Error: %s", e)


# =====================================================================
# 🛒 3. Purchase Posting → InvoiceService
# =====================================================================
# 📅 تعديل تاريخ فاتورة معتمدة (من لوحة الأدمن) ⇒ قيدها في الدفتر يتنقل معاها.
#    الفحص قبل الحفظ (فترة مقفولة ⇒ رفض من غير ما الفاتورة تتحفظ)، والنقل بعده.
@receiver(pre_save, sender=SaleInvoice)
@receiver(pre_save, sender=PurchaseInvoice)
def check_invoice_redate(sender, instance, update_fields=None, **kwargs):
    instance._redate_to = None
    if not instance.pk or instance.date_created is None:
        return
    if update_fields is not None and 'date_created' not in update_fields:
        return   # حفظ جزئي (إجماليات/مدفوع…) — مفيش تغيير تاريخ، ومن غير query زيادة
    old = sender.objects.filter(pk=instance.pk).values_list('date_created', flat=True).first()
    if old is None or old == instance.date_created:
        return
    from .services.accounting_service import AccountingService
    AccountingService.check_invoice_redate(instance, instance.date_created)
    instance._redate_to = instance.date_created


@receiver(post_save, sender=SaleInvoice)
@receiver(post_save, sender=PurchaseInvoice)
def move_invoice_entries_on_redate(sender, instance, created=False, **kwargs):
    new_dt = getattr(instance, '_redate_to', None)
    if created or new_dt is None:
        return
    instance._redate_to = None
    from .services.accounting_service import AccountingService
    AccountingService.move_invoice_entries(instance, new_dt)


@receiver(post_save, sender=PurchaseInvoice)
def execute_purchase_posting(sender, instance, **kwargs):
    if instance.status == 'posted' and not instance.is_applied:
        InvoiceService.execute_purchase(instance)


# =====================================================================
# 💸 4. Sale Posting → InvoiceService
# =====================================================================
@receiver(post_save, sender=SaleInvoice)
def execute_sale_posting(sender, instance, created=False, **kwargs):
    if instance.status == 'posted' and not instance.is_applied:
        InvoiceService.execute_sale(instance)
    elif (instance.status == 'posted' and not created and not instance.is_return
          and getattr(instance, '_previous_status', 'posted') != 'posted'):
        # أمر شغل اتسلّم: مخزونه وآجله وقيده اتسجّلوا وقت حفظه (is_applied)،
        # فـ execute_sale مابيشتغلش — بس عمولات الفنيين/البائعين بتستحق
        # دلوقتي (الفني ممكن يكون اتعيّن على الخدمة بعد الحفظ). Idempotent.
        try:
            InvoiceService.accrue_technician_commissions(instance)
            InvoiceService.accrue_sales_commissions(instance)
        except Exception as exc:  # noqa: BLE001 — never blocks the delivery
            logger.warning("[COMMISSION] accrual on delivery failed for INV #%s: %s", instance.pk, exc)
        # 🚗 عداد العربية وموعد صيانتها الجاية — قبل إعادة حساب التنبيهات (recompute_nudges_on_jc_post
        #    مسجّل بعد الإشارة دي فبيشوف العداد الجديد).
        try:
            InvoiceService.update_vehicle_telemetry(instance)
        except Exception as exc:  # noqa: BLE001 — never blocks the delivery
            logger.warning("[VEHICLE] telemetry update on delivery failed for INV #%s: %s", instance.pk, exc)
        # 🎁 نقاط الولاء بتستحق وقت التسليم (أمر الشغل مابيعدّيش على execute_sale)
        InvoiceService.recalc_loyalty_points([instance.customer_id])


@receiver(post_save, sender=SaleInvoice)
def create_customer_feedback_on_post(sender, instance, **kwargs):
    """Pillar 4 — when an invoice transitions to 'posted', mint a public UUID
    feedback record so the cashier can share the rating link with the customer."""
    if instance.status == 'posted':
        CustomerFeedback.objects.get_or_create(sale_invoice=instance)


# =====================================================================
# 🚚 5. Stock Transfer → InventoryService
# =====================================================================
@receiver(pre_save, sender=StockTransfer)
def execute_stock_transfer(sender, instance, **kwargs):
    """تغيير حالة تحويل موجود ← أثره على المخزون (InventoryService)."""
    if not instance.id:
        return   # الجديد بيتطبّق بعد الحفظ (محتاج رقم للحركة)
    old = StockTransfer.objects.filter(id=instance.id).first()
    if old is None:
        return
    moved = (old.product_id, old.from_branch_id, old.to_branch_id, old.quantity) != \
        (instance.product_id, instance.from_branch_id, instance.to_branch_id, instance.quantity)
    if moved and old.status != 'pending':
        from django.core.exceptions import ValidationError
        raise ValidationError(_t("التحويل خرج من الفرع — مينفعش تغيّر الصنف أو الكمية أو الفروع. "
                                 "ألغيه واعمل تحويل جديد."))
    InventoryService.apply_transfer_transition(instance, old.status, instance.status)


@receiver(post_save, sender=StockTransfer)
def execute_new_stock_transfer(sender, instance, created=False, **kwargs):
    """تحويل اتعمل على طول «في الطريق» أو «تم الاستلام» ← نفس أثر الانتقال من «قيد الانتظار»."""
    if created and instance.status != 'pending':
        InventoryService.apply_transfer_transition(instance, 'pending', instance.status)


# =====================================================================
# 🌐 6. B2B Marketplace Sync → InventoryService
# =====================================================================
@receiver(post_save, sender=Inventory)
def sync_to_global_b2b_marketplace(sender, instance, **kwargs):
    InventoryService.dispatch_b2b_sync(instance)


@receiver(post_delete, sender=Inventory)
def remove_from_global_b2b_marketplace(sender, instance, **kwargs):
    InventoryService.dispatch_b2b_delete(instance)


# =====================================================================
# 🛒 6.5 FixIt Website Sync — أي حركة مخزون تتبعت للموقع الإلكتروني
# =====================================================================
@receiver(post_save, sender=Inventory)
@receiver(post_delete, sender=Inventory)
def sync_stock_to_fixit_website(sender, instance, **kwargs):
    from .services import fixit_sync
    if fixit_sync.is_enabled():
        fixit_sync.push_stock(instance.product)


# =====================================================================
# ↩️ 6.6 مرتجع بيع اتعتمد لطلب جه من الموقع ← الموقع يتبلّغ (بعد ما الحفظ يثبت)
# =====================================================================
@receiver(post_save, sender=SaleInvoice)
def sync_return_to_fixit_website(sender, instance, created=False, **kwargs):
    if not (instance.is_return and instance.status == 'posted'):
        return
    if not created and getattr(instance, '_previous_status', None) == 'posted':
        return   # حفظ تاني لمرتجع معتمد من قبل كده
    from .services import fixit_sync
    if not fixit_sync.is_enabled():
        return

    def _push():
        try:
            fixit_sync.push_return(instance)
        except Exception as exc:  # noqa: BLE001 — المرتجع اتسجّل خلاص، والمنبّه هيعيد الإرسال
            logger.warning("FixIt return sync failed (non-blocking): %s", exc)
    transaction.on_commit(_push)


# =====================================================================
# 🛒 6.7 FixIt Website Product Sync — أي منتج جديد أو معدّل يتبعت للموقع
# لما نضيف منتج جديد أو نعدّل بياناته (سعر/اسم/صورة/توافقية)، نبعته
# للموقع تلقائياً (upsert بالـ part_number) — من غير ما نستنى أمر
# المزامنة الكاملة. كده أي منتج نضيفه هنا يظهر على الموقع فوراً.
# =====================================================================
@receiver(post_save, sender=Product)
def sync_product_to_fixit_website(sender, instance, **kwargs):
    # الـ public schema مفيهاش منتجات tenant — نتجاهله
    if connection.schema_name == 'public':
        return
    from .services import fixit_sync
    if not fixit_sync.is_enabled():
        return
    if not instance.is_active:
        return
    try:
        fixit_sync.push_product(instance)
    except Exception as exc:  # لا يوقف حفظ المنتج أبداً
        logger.warning("FixIt product sync failed (non-blocking): %s", exc)


# =====================================================================
# 🛡️ 6.6 Return Guard — القطع المستعملة/التوالف تحتاج تصوير عند الصرف
# لما يتباع سطر قطعة مستعملة/كور بننشئ حارس مرتجعات (بانتظار التصوير)
# عشان الموظف يبقى قدامه Checklist يصوّر القطعة قبل ما تطلع.
# =====================================================================
@receiver(post_save, sender=SaleInvoiceItem)
def open_return_guard_for_used_part(sender, instance, created, **kwargs):
    if not created:
        return
    invoice = getattr(instance, 'invoice', None)
    # المرتجع نفسه مش محتاج حارس، والحارس للقطع المستعملة/التوالف بس
    if invoice is not None and getattr(invoice, 'is_return', False):
        return
    product = getattr(instance, 'product', None)
    if not product or getattr(product, 'condition', 'new') not in ('used', 'core'):
        return
    try:
        from .services import return_verification
        return_verification.get_or_create_guard_for_item(instance)
    except Exception as exc:  # لا يوقف عملية البيع أبداً
        logger.warning("Return guard auto-open failed (non-blocking): %s", exc)


# =====================================================================
# 📋 7. Audit Trail → AuditService
# =====================================================================
def _audit_pre_save(sender, instance, **kwargs):
    AuditService.snapshot_before_save(sender, instance)


def _audit_post_save(sender, instance, created, **kwargs):
    AuditService.log_save(sender, instance, created)


def _audit_post_delete(sender, instance, **kwargs):
    AuditService.log_delete(sender, instance)


# Connect audit signals to all audited models
for _model_name in AUDITED_MODELS:
    try:
        from . import models as _inv_models
        _model_cls = getattr(_inv_models, _model_name, None)
        if _model_cls:
            pre_save.connect(_audit_pre_save, sender=_model_cls, dispatch_uid=f'audit_pre_{_model_name}')
            post_save.connect(_audit_post_save, sender=_model_cls, dispatch_uid=f'audit_post_{_model_name}')
            post_delete.connect(_audit_post_delete, sender=_model_cls, dispatch_uid=f'audit_del_{_model_name}')
    except Exception as e:
        logger.warning("[AUDIT] Could not connect signals for %s: %s", _model_name, e)


# =====================================================================
# 📊 8. Accounting Entries → TreasuryService
# =====================================================================
@receiver(post_save, sender=FinancialTransaction)
def generate_accounting_entries_from_transaction(sender, instance, created, **kwargs):
    if created:
        TreasuryService.generate_accounting_entries(instance)


# =====================================================================
# 📦 9. Inventory Movement Tracking → InventoryService
# =====================================================================
@receiver(post_save, sender=Inventory)
def track_inventory_movement(sender, instance, **kwargs):
    InventoryService.track_movement(instance)


# =====================================================================
# 🚨 10. Stock Alerts → InventoryService
# =====================================================================
@receiver(post_save, sender=Inventory)
def check_stock_alerts(sender, instance, **kwargs):
    InventoryService.check_alerts(instance)


# =====================================================================
# 💰 11. Treasury Balance Update → TreasuryService
# =====================================================================
@receiver(post_save, sender=FinancialTransaction)
def update_treasury_balance(sender, instance, created, **kwargs):
    if created:
        TreasuryService.update_balance(instance)


@receiver(post_delete, sender=FinancialTransaction)
def reverse_treasury_balance_on_delete(sender, instance, **kwargs):
    TreasuryService.reverse_balance_on_delete(instance)


@receiver(pre_delete, sender=FinancialTransaction)
def unpost_ledger_on_transaction_delete(sender, instance, **kwargs):
    """
    A deleted treasury movement takes its journal entry with it.

    🐛 [FIX]: الحذف من الأدمن (أو أي مكان غير شاشتي المصاريف والفواتير) كان
    بيرجّع رصيد الخزنة بس — القيد بيفضل في الدفتر يتيم (FK بيبقى NULL)،
    فالنقدية في ميزان المراجعة بتبعد عن أرصدة الخزائن. في فترة مقفولة القيد
    بيتعكس بتاريخ النهارده بدل ما يتمسح.
    """
    from inventory.models import AccountingEntry, JournalEntry
    from inventory.services.accounting_service import AccountingService
    AccountingService.unpost(
        JournalEntry.objects.filter(financial_transaction=instance),
        reason=f"حذف حركة الخزنة #{instance.pk} — {instance.description or ''}"[:255],
    )
    # Legacy (pre-journal) lines keyed only on the transaction.
    AccountingEntry.objects.filter(financial_transaction=instance, journal_entry__isnull=True).delete()


@receiver(post_delete, sender=FinancialTransaction)
def restore_commission_on_payout_delete(sender, instance, **kwargs):
    """Deleting a commission payout gives the employee the amount back —
    the cash returns to the treasury, so the commission is owed again."""
    from inventory.services.accounting_service import is_commission_payout
    if instance.transaction_type != 'out' or not is_commission_payout(instance):
        return
    from inventory.models import EmployeeProfile
    EmployeeProfile.objects.filter(pk=instance.employee_id).update(
        commission_balance=models.F('commission_balance') + instance.amount)


# =====================================================================
# 🏢 12. Employee Profile Auto-Creation (lightweight, stays in signals)
# =====================================================================
from django.contrib.auth.models import User
from .models import EmployeeProfile

@receiver(post_save, sender=User)
def create_employee_profile(sender, instance, created, **kwargs):
    if created and connection.schema_name != 'public':
        EmployeeProfile.objects.get_or_create(user=instance)


# =====================================================================
# 📈 13. Product Price History (lightweight, stays in signals)
# =====================================================================
from .models import ProductPriceHistory

@receiver(pre_save, sender=Product)
def track_product_price_changes(sender, instance, **kwargs):
    if instance.pk:
        try:
            old = Product.objects.get(pk=instance.pk)
            if old.retail_price != instance.retail_price or old.average_cost != instance.average_cost:
                ProductPriceHistory.objects.create(
                    product=instance,
                    old_retail=old.retail_price, new_retail=instance.retail_price,
                    old_cost=old.average_cost, new_cost=instance.average_cost,
                )
        except Product.DoesNotExist:
            pass


# =====================================================================
# 🌐 14. B2B Product Sync → InventoryService
# =====================================================================
@receiver(post_save, sender=Product)
def sync_b2b_marketplace(sender, instance, **kwargs):
    if connection.schema_name == 'public':
        return
    if instance.is_b2b_published and instance.is_active:
        # إنشاء طلب نشر بدلاً من النشر المباشر — يحتاج موافقة الإدارة
        from inventory.models import B2BListingRequest
        from inventory.services.audit_service import AuditService
        existing_pending = B2BListingRequest.objects.filter(
            product=instance, status='pending',
        ).exists()
        if not existing_pending:
            B2BListingRequest.objects.create(
                product=instance,
                requested_price=InventoryService.b2b_market_price(instance),
                requested_by=AuditService.get_request_user(),
            )
    elif not instance.is_b2b_published:
        # إلغاء النشر — يُزال فوراً بدون موافقة
        InventoryService.sync_product_to_b2b(instance)


# =====================================================================
# 🏎️ 15. Scrap Dismantling Yield → InventoryService
# =====================================================================
@receiver(pre_save, sender=ScrapDismantlingJob)
def _track_scrap_completion_change(sender, instance, **kwargs):
    if instance.pk:
        try:
            instance._was_completed = (
                ScrapDismantlingJob.objects
                .filter(pk=instance.pk)
                .values_list('is_completed', flat=True)
                .first()
            )
        except Exception:
            instance._was_completed = None
    else:
        instance._was_completed = False


@receiver(post_save, sender=ScrapDismantlingJob)
def execute_scrap_dismantling_yield(sender, instance, **kwargs):
    was_completed = getattr(instance, '_was_completed', None)
    if instance.is_completed and was_completed is False:
        InventoryService.execute_scrap_yield(instance)


# =====================================================================
# 🔮 Predictive Maintenance — instant nudge recompute after JC posts
# =====================================================================
@receiver(pre_save, sender=SaleInvoice)
def _stamp_previous_status_for_nudge_hook(sender, instance, **kwargs):
    """Capture the prior status so the post_save hook can detect a real
    transition into 'posted' (not just a re-save of an already-posted JC).
    Stamped as a transient attribute — never persisted to DB."""
    if not instance.pk:
        instance._previous_status = None
        return
    try:
        previous = SaleInvoice.objects.only('status').get(pk=instance.pk)
        instance._previous_status = previous.status
    except SaleInvoice.DoesNotExist:
        instance._previous_status = None


@receiver(post_save, sender=SaleInvoice)
def recompute_nudges_on_jc_post(sender, instance, created, **kwargs):
    """When a maintenance Job Card flips to 'posted', the customer JUST
    received that service. We MUST recompute their vehicle's nudges
    immediately — otherwise the CRM dashboard could send an "oil change
    overdue" reminder 10 minutes after the customer paid for one.

    Edge cases handled:
        • Re-saving an already-posted JC → no-op (status didn't transition)
        • Non-maintenance JC (parts-only sale) → no-op
        • JC without a vehicle → no-op
        • Compute failure → logged but NEVER blocks the save (the JC must
          post successfully even if the nudge engine is degraded)
    """
    if instance.status != 'posted':
        return
    if instance.invoice_type != 'maintenance':
        return
    if not instance.vehicle_id:
        return

    # Only fire on the actual transition into 'posted' — not on every
    # subsequent save of an already-posted invoice.
    previous = getattr(instance, '_previous_status', None)
    if not created and previous == 'posted':
        return

    try:
        from inventory.predictive_engine import compute_nudges_for_vehicle
        compute_nudges_for_vehicle(instance.vehicle, persist=True)
    except Exception as exc:
        # Belt-and-braces: a buggy predictive engine must never block the
        # invoice-post pipeline. Log and move on; the daily 4:30 AM sweep
        # will repair the state.
        import logging
        logging.getLogger('mouss_tec_core').exception(
            "[recompute_nudges_on_jc_post] JC #%s recompute failed: %s "
            "(daily sweep will repair)", instance.id, exc,
        )


# =====================================================================
# 🕘 django-simple-history — مستخدم من schema تانية مايتكتبش في الـ history
# =====================================================================
from simple_history.signals import pre_create_historical_record


@receiver(pre_create_historical_record, dispatch_uid='history_user_same_schema_only')
def drop_cross_schema_history_user(sender, history_instance, **kwargs):
    """🐛 [FIX]: الـ history بياخد request.user من الـ middleware — وتسجيل شركة جديدة
    وانت داخل على mousstec.com بيعمل خزنة جوه الشركة الجديدة، فالـ history_user
    بيبقى مستخدم من schema الـ public ⇒ foreign key بيقع والتسجيل كله بيترجع."""
    from erp_core.middleware import _audit_thread_local
    req_schema = getattr(_audit_thread_local, 'schema', None)
    if (req_schema is not None and req_schema != connection.schema_name
            and getattr(history_instance, 'history_user_id', None) is not None):
        history_instance.history_user_id = None
