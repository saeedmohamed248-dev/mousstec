from __future__ import annotations

from celery import shared_task
from django.utils import timezone
from datetime import timedelta
from django.db import transaction
from django.core.exceptions import ValidationError
from django.db.models import F, Min, Sum
from clients.models import Client
import logging

from django.conf import settings

from erp_core.orchestrator import run_agent_safely, AgentEventBus, AgentHealthMonitor, dlq
from clients.services.modules import skip_if_disabled

# تهيئة رادار المراقبة
logger = logging.getLogger('mouss_tec_core')

# =====================================================================
# 📨 1. وكيل الترحيب الذكي (Zero-Trust Omni-Channel Dispatcher)
# =====================================================================
@shared_task(bind=True, max_retries=3, default_retry_delay=60)
def async_welcome_bot_task(self, client_name, client_phone, business_type, full_login_url, admin_user, secret_credential=None):
    """
    يتلقى الأوامر من الـ Provisioning Orchestrator (signals.py).
    🚀 ابتكار: مهيأ للتعامل مع الروابط السحرية (Magic Links) المطبقة في معمارية Zero-Trust.
    """
    try:
        # 🐛 [FIX]: المطابع كانت بتتوصف «تجارة قطع الغيار» (أي نوع غير الصيانة كان بيقع في الـ else)
        type_str = {
            'service_center': "مركز الصيانة", 'both': "مركز الصيانة",
            'print_shop': "المطبعة", 'design_studio': "استوديو التصميم", 'print_and_design': "المطبعة والتصميم",
        }.get(business_type, "تجارة قطع الغيار")
        
        # صياغة الرسالة بنظام الـ Magic Link أو Credentials
        msg = (
            f"مرحباً بك في Mouss Tec Ecosystem 🚀\n\n"
            f"تم تأسيس نظام {type_str} الخاص بك ({client_name}) بنجاح.\n\n"
            f"🌐 ادخل لغرفة العمليات الآن: {full_login_url}\n"
            f"👤 الدخول مخصص للمسؤول: {admin_user}\n"
        )
        
        # دعم رجعي (Backward Compatibility) في حال تم إرسال باسورد بدلاً من التوكن
        if secret_credential and "token=" not in full_login_url:
            msg += f"🔑 كلمة المرور المؤقتة: {secret_credential}\n"
            
        msg += "\nنتمنى لك أرباحاً هائلة والتفوق على منافسيك!"

        # 🐛 [FIX — دورة ناقصة]: البوت كان «stub» — بيكتب «dispatched» في اللوج ومابيبعتش حاجة.
        #    دلوقتي واتساب من رقم المنصة (نفس تذكير التجديد) — قالب WHATSAPP_WELCOME_TEMPLATE لو
        #    متظبط ({{1}} الشركة، {{2}} رابط الدخول)، وإلا رسالة نصية. الإيميل بيوصل من شاشة التسجيل.
        from django.conf import settings as _s
        from clients.services.whatsapp_notify import send_platform_whatsapp
        tpl = getattr(_s, 'WHATSAPP_WELCOME_TEMPLATE', '')
        sent = bool(client_phone) and send_platform_whatsapp(
            client_phone, template=tpl, params=(client_name, full_login_url), text='' if tpl else msg)
        logger.info("📨 [AI WELCOME BOT]: onboarding message for %s — whatsapp %s.",
                    client_name, 'sent' if sent else 'not sent')
        # print(msg) # مفيد للعرض أثناء الـ Local Development
        
    except Exception as exc:
        logger.warning(f"⚠️ [AI WELCOME BOT]: Delivery failed for {client_name}. Retrying... ({self.request.retries}/3)")
        raise self.retry(exc=exc)

# =====================================================================
# 📧 Helper: إرسال تحذير تجديد للعميل (email — مع stub لـ WhatsApp)
# =====================================================================
def _send_subscription_warning(tenant, *, days_left: int, is_trial: bool):
    """
    يبعت email للـ tenant بإن اشتراكه/تجربته قربت تنتهي. لو فيه phone بنـ log
    رسالة WhatsApp جاهزة للإرسال (الـ provider integration نقطة توسعة لاحقة).
    Idempotency: cache key per (tenant, days_left) يمنع إعادة الإرسال نفس اليوم.
    """
    from django.core.cache import cache
    from django.conf import settings
    from django.core.mail import send_mail
    import os

    cache_key = f"dunning_sent:{tenant.schema_name}:{days_left}:{timezone.localdate()}"
    if cache.get(cache_key):
        return  # اتبعت دلوقتي — متبعتش تاني

    base_domain = os.getenv('BASE_DOMAIN', getattr(settings, 'BASE_DOMAIN', 'mousstec.com'))
    # 🐛 [FIX]: الرابط على الدومين الرئيسي والمالك مش داخل هناك — من غير التوكن الموقّع مايقدرش
    #    يفتح فاتورة التجديد (clients.views.subscription_views.shop_pay_allowed)
    from clients.views.subscription_views import pay_token_for
    pricing_url = f"https://{base_domain}/pricing/?shop={tenant.schema_name}&pt={pay_token_for(tenant.schema_name)}"

    if is_trial:
        period_word = "الفترة التجريبية"
    else:
        period_word = "اشتراك Mouss Tec"

    if days_left == 0:
        subject = f"⚠️ {period_word} ينتهي اليوم — Mouss Tec"
        body_intro = f"عزيزي {tenant.name}،\n\n{period_word} الخاصة بشركتك تنتهي اليوم."
    elif days_left == 1:
        subject = f"⏰ {period_word} ينتهي بكرة — Mouss Tec"
        body_intro = f"عزيزي {tenant.name}،\n\n{period_word} الخاصة بشركتك تنتهي خلال يوم واحد."
    else:
        subject = f"🔔 {period_word} ينتهي خلال {days_left} أيام — Mouss Tec"
        body_intro = f"عزيزي {tenant.name}،\n\n{period_word} الخاصة بشركتك تنتهي خلال {days_left} أيام."

    # 🔁 عليه تجديد تلقائي بكارت محفوظ ⇒ «هنخصم يوم كذا» بدل «جدّد» (العميل يقدر يوقفه قبلها)
    auto = _auto_renew_notice(tenant) if (not is_trial and days_left > 0) else ''
    if auto:
        subject = f"🔁 اشتراك Mouss Tec هيتجدد تلقائياً خلال {days_left} يوم"
        body = f"{body_intro}\n\n{auto}\nمش محتاج تعمل حاجة.\n\nشكراً لثقتك في Mouss Tec 🚀"
    else:
        body = (
            f"{body_intro}\n\n"
            f"لضمان عدم انقطاع الخدمة، يرجى التجديد من خلال:\n{pricing_url}\n\n"
            # 🐛 [FIX]: الرسالة كانت بتقول «بعد 3 أيام يدخل وضع القراءة فقط وبعدها يتعلّق» —
            #    السيستم فعلياً بيدّي 3 أيام سماح شغّالة عادي وبعدها بيقف (والتجربة مالهاش سماح).
            + ("بعد ما التجربة تخلص، الدخول بيقف لحد ما تشترك — بياناتك بتفضل محفوظة.\n\n" if is_trial else
               "بعد انتهاء الاشتراك عندك 3 أيام سماح شغّال فيهم عادي، "
               "وبعدها الدخول بيقف لحد التجديد — بياناتك بتفضل محفوظة.\n\n")
            + "شكراً لثقتك في Mouss Tec 🚀"
        )

    # Email: لو SMTP متضبط
    recipient = (tenant.email or '').strip()
    if recipient and getattr(settings, 'EMAIL_HOST', ''):
        # 🐛 UTF-8 encoding عشان الـ Arabic subject/body يوصل صح عبر SMTP
        from django.core.mail import EmailMessage
        msg = EmailMessage(
            subject=subject,
            body=body,
            from_email=None,  # DEFAULT_FROM_EMAIL
            to=[recipient],
        )
        msg.encoding = 'utf-8'
        try:
            msg.send(fail_silently=True)
        except Exception:
            logger.warning(f"[DUNNING] email send failed for {tenant.schema_name}", exc_info=True)

    # 📱 WhatsApp من رقم المنصة (كان stub بيكتب في اللوج بس) — القالب المتوافَق عليه من Meta
    #    (WHATSAPP_RENEWAL_TEMPLATE): {{1}} الشركة، {{2}} الاشتراك/التجربة، {{3}} الأيام، {{4}} رابط التجديد
    if tenant.phone and not auto:
        from clients.services.whatsapp_notify import send_platform_whatsapp
        send_platform_whatsapp(
            tenant.phone, country=getattr(tenant, 'country', 'EG') or 'EG',
            template=getattr(settings, 'WHATSAPP_RENEWAL_TEMPLATE', ''),
            params=[tenant.name, period_word, days_left, pricing_url],
            text=f"{body_intro}\n\nجدّد من هنا عشان الخدمة ماتقفش:\n{pricing_url}",
        )

    cache.set(cache_key, True, timeout=86400)  # 24 hours


def _auto_renew_notice(tenant) -> str:
    try:
        from clients.models import TenantSubscription
        from clients.services.auto_renew import active_card, auto_renew_enabled
        if not auto_renew_enabled():
            return ''
        sub = TenantSubscription.objects.filter(tenant=tenant, auto_renew=True).select_related('plan').first()
        card = active_card(tenant) if sub and sub.plan else None
        if card is None:
            return ''
        months = sub.billing_cycle_months or 1
        return (f"التجديد التلقائي شغّال: هنخصم {sub.plan.price_for_period(months)} ج.م من الكارت "
                f"•••• {card.last4} قبل نهاية الاشتراك بيوم (لـ {months} شهر). "
                f"تقدر توقفه من «إدارة الاشتراك» في السيستم.")
    except Exception:
        logger.warning("[DUNNING] auto-renew notice failed for %s", tenant.schema_name, exc_info=True)
        return ''


# =====================================================================
# 📢 Broadcast campaign sender — runs in background to avoid HTTP timeout
# =====================================================================
@shared_task(bind=True, name='clients.tasks.send_broadcast_campaign')
def send_broadcast_campaign(self, campaign_id):
    from clients.models import BroadcastCampaign
    from clients.services.broadcast import send_campaign
    try:
        campaign = BroadcastCampaign.objects.get(pk=campaign_id)
    except BroadcastCampaign.DoesNotExist:
        logger.warning("send_broadcast_campaign: campaign #%s not found", campaign_id)
        return
    try:
        send_campaign(campaign)
    except Exception as e:
        logger.exception("send_broadcast_campaign #%s failed", campaign_id)
        campaign.status = 'failed'
        campaign.error_log = f"{type(e).__name__}: {e}"
        campaign.save(update_fields=['status', 'error_log'])


@shared_task(name='clients.tasks.send_whatsapp_outreach_batch')
def send_whatsapp_outreach_batch(batch):
    """📲 رسايل مالك المنصة للشركات من رقم المنصة (/superadmin/whatsapp/) — في الخلفية."""
    from clients.services.whatsapp_outreach import send_api_batch
    return send_api_batch(batch)


# =====================================================================
# 💸 2. وكيل إدارة المطالبات والتعليق (Dunning & Grace Period Enforcer)
# =====================================================================
def _log_auto_suspensions(qs, reason):
    try:
        from clients.models import PlatformEvent
        PlatformEvent.objects.bulk_create([
            PlatformEvent(event_type='suspension', tenant_schema=t.schema_name, tenant_name=t.name,
                          user_name='system', description=f"تعليق آلي «{t.name}» — {reason}")
            for t in qs.only('schema_name', 'name')
        ])
    except Exception:
        logger.exception("[CRON GUARD] suspension audit log failed")


@shared_task
def orchestrate_billing_and_suspensions():
    """
    🚀 ابتكار Dunning Management:
    لا يغلق الحسابات فجأة! يرسل تحذيرات قبل الانتهاء بـ 3 أيام، ويحترم فترة السماح (Grace Period)
    ويطبق الـ Bulk Update لتفادي الـ N+1 Queries.
    """
    # 🐛 [FIX]: كانت timezone.now().date() (تاريخ UTC) والمهمة بتشتغل 12:05 بالليل بتوقيت
    #    القاهرة = 10:05 مساءً UTC يوم امبارح: التعليق بيتأخر يوم، تحذير «باقي 3 أيام» بيوصل
    #    وفاضل يومين، «ينتهي اليوم» بيوصل بعد ما انتهى، والتخفيض المؤجّل بيتطبّق متأخر يوم.
    today = timezone.localdate()
    # نبعت تحذيرات في أكتر من نقطة عشان العميل ميتفاجئش — 3 أيام، يوم واحد، يوم
    # الانتهاء نفسه. الـ orchestrate task بيتشغّل يومياً، فكل tenant بياخد على
    # الأكتر notification واحد لكل warning window.
    warning_windows = [3, 1, 0]  # أيام متبقية للتحذير
    grace_period_deadline = today - timedelta(days=3)

    try:
        # -------------------------------------------------------------
        # أ. مرحلة التحذير الاستباقي (Early Warning - Retention)
        # -------------------------------------------------------------
        warned_count = 0
        for days_ahead in warning_windows:
            warning_date = today + timedelta(days=days_ahead)
            expiring_trials = Client.objects.filter(
                status='trial', trial_ends_at=warning_date, is_active=True
            ).exclude(schema_name='public')
            expiring_active = Client.objects.filter(
                status='active', subscription_end_date=warning_date, is_active=True
            ).exclude(schema_name='public')

            for tenant in list(expiring_trials) + list(expiring_active):
                try:
                    _send_subscription_warning(
                        tenant,
                        days_left=days_ahead,
                        is_trial=(tenant.status == 'trial'),
                    )
                    warned_count += 1
                except Exception as send_err:
                    logger.warning(
                        f"⚠️ [DUNNING]: notification failed for {tenant.schema_name} "
                        f"({days_ahead}d left) — {send_err}"
                    )

        if warned_count > 0:
            logger.info(f"🔔 [DUNNING SYSTEM]: {warned_count} renewal warnings dispatched.")

        # -------------------------------------------------------------
        # ب. مرحلة الإغلاق الناعم (Soft/Hard Suspension) - Bulk Update
        # -------------------------------------------------------------
        # 1. إيقاف الفترات التجريبية المنتهية (التريال ليس له فترة سماح)
        expired_trials = Client.objects.filter(status='trial', trial_ends_at__lt=today, is_active=True).exclude(schema_name='public')
        # 🧾 [FIX]: التعليق الآلي ماكانش بيتسجّل في سجل التدقيق — مالك المنصة
        #    مايعرفش مين اتقفل إمتى وليه. بنسجّل حدث لكل شركة قبل الـ bulk update.
        _log_auto_suspensions(expired_trials, 'انتهاء الفترة التجريبية')
        trials_suspended = expired_trials.update(status='suspended')

        # 2. إيقاف الاشتراكات المدفوعة التي استنفدت فترة السماح (Grace Period Ended)
        expired_active = Client.objects.filter(status='active', subscription_end_date__lt=grace_period_deadline, is_active=True).exclude(schema_name='public')
        _log_auto_suspensions(expired_active, 'انتهاء الاشتراك + 3 أيام سماح')
        active_suspended = expired_active.update(status='suspended')
        
        total_suspended = trials_suspended + active_suspended

        # ⬇️ التخفيضات المدفوعة اللي فترتها بدأت النهارده
        try:
            from clients.services.platform_billing import apply_scheduled_plan_changes
            switched = apply_scheduled_plan_changes(today)
            if switched:
                logger.info(f"⬇️ [BILLING]: applied {switched} scheduled plan change(s).")
        except Exception as switch_err:
            logger.error(f"🔴 [BILLING]: scheduled plan changes failed — {switch_err}")
        if total_suspended > 0:
            logger.info(f"🔒 [CRON GUARD]: Successfully suspended {trials_suspended} trials and {active_suspended} expired subscriptions.")
            
        return f"Billing Cron Orchestrated: {warned_count} Warned | {total_suspended} Suspended Safely."
        
    except Exception as e:
        logger.error(f"🔴 [CRON GUARD FATAL ERROR]: Billing orchestration crashed - {e}")
        return f"Failed: {e}"

@shared_task(name='clients.tasks.auto_renew_subscriptions')
def auto_renew_subscriptions():
    """🔁 خصم التجديد من الكروت المحفوظة قبل نهاية الاشتراك بيوم (clients/services/auto_renew.py).
    مقفول لحد ما PAYMOB_AUTO_RENEW يتفعّل."""
    from clients.services.auto_renew import renew_due_subscriptions
    return renew_due_subscriptions()


# =====================================================================
# 🤖 3. وكيل الثقة ومكافحة الاحتيال (AI Time-Decay Trust Orchestrator)
# =====================================================================
@shared_task
def update_market_trust_scores():
    """
    محرك تقييم التجار بالذكاء الاصطناعي:
    🚀 ابتكار: يستخدم الـ Bulk Update لتحديث 100,000 تاجر في ثوانٍ.
    🚀 ابتكار: خوارزمية التآكل الزمني (Time-Decay) لمعاقبة الخمول.
    """
    # جلب التجار النشطين فقط
    active_merchants = Client.objects.filter(is_active=True, is_marketplace_active=True)
    
    updates_to_save = []
    auto_banned_count = 0
    today = timezone.now().date()
    
    for tenant in active_merchants:
        try:
            base_score = 100
            
            # 1. عقوبة النزاعات (Dispute Penalty - Harsh)
            if tenant.dispute_rate > 0:
                base_score -= int(tenant.dispute_rate * 3) # تغليظ العقوبة لردع المحتالين
            
            # 2. مكافأة الإنجاز وخوارزمية التآكل (Velocity & Decay Algorithm)
            # نحسب عمر حساب التاجر بالشهور
            account_age_days = (today - tenant.created_on).days if tenant.created_on else 1
            account_age_months = max(account_age_days / 30.0, 1)
            
            # سرعة الصفقات (Deals per month)
            velocity = getattr(tenant, 'successful_deals', 0) / account_age_months
            
            if velocity > 5: # تاجر نشط جداً
                base_score += 10
            elif velocity < 0.5 and account_age_months > 3: # تاجر خامل لأكثر من 3 شهور
                base_score -= 5 # عقوبة التآكل الزمني

            # ضبط النقاط النهائية
            new_trust_score = max(min(base_score, 100), 1)
            
            # تحديث الكائن في الذاكرة (Memory)
            tenant.ai_trust_score = new_trust_score
            
            # 3. الحظر الآلي لحماية السوق (Auto-Ban Mechanism)
            if tenant.ai_trust_score < 40 and not getattr(tenant, 'is_fraud_flagged', False):
                tenant.is_fraud_flagged = True
                auto_banned_count += 1
                logger.critical(f"🚨 [AI SHIELD]: Tenant '{tenant.schema_name}' AUTO-BANNED (Score: {tenant.ai_trust_score}).")
                
            updates_to_save.append(tenant)
            
        except Exception as e:
            logger.error(f"🔴 [AI SHIELD ERROR]: Calculation failed for '{tenant.schema_name}' - {e}")
            continue
            
    # ⚡ تحديث مجمع (Bulk Update) لدفع البيانات دفعة واحدة بدلاً من استعلامات N+1 الخانقة
    if updates_to_save:
        try:
            # تقسيم التحديثات لكتل (Batches) لتفادي اختناق الذاكرة في قواعد البيانات الضخمة
            Client.objects.bulk_update(updates_to_save, ['ai_trust_score', 'is_fraud_flagged'], batch_size=1000)
            logger.info(f"🛡️ [AI SHIELD]: Trust scores synchronized for {len(updates_to_save)} merchants.")
        except Exception as e:
            logger.error(f"🔴 [AI SHIELD FATAL]: Bulk update crashed - {e}")
            
    return f"AI Trust Orchestrator: Synced {len(updates_to_save)} merchants. Banned {auto_banned_count} fraudsters."


# =====================================================================
# 🌐 4. وكيل مزامنة سوق B2B (B2B Marketplace Sync Task)
# =====================================================================

@shared_task(bind=True, max_retries=3, default_retry_delay=30, name='clients.tasks.async_sync_b2b_marketplace_product')
def async_sync_b2b_marketplace_product(self, schema_name: str, product_id: int):
    """
    يتلقى الإشارة من وكيل B2B Sync في inventory/signals.py (كل تغيير مخزون).
    يُحدِّث الكمية/الاسم لإعلان موجود ومعتمد في GlobalB2BMarketplace، أو
    يشيله لو المخزون خلص أو النشر اتلغى. الإنشاء الأول بيحصل بس من موافقة
    الإدارة على B2BListingRequest (InventoryService.approve_b2b_listing).

    السلسلة: تغيير المخزون → B2B Sync Agent (signal) → هذه المهمة → GlobalB2BMarketplace
    """
    def _execute():
        from django_tenants.utils import schema_context
        from clients.models import GlobalB2BMarketplace, Client
        from django.apps import apps

        # 1. قراءة بيانات المنتج من سكيما الورشة
        with schema_context(schema_name):
            Product   = apps.get_model('inventory', 'Product')
            Inventory = apps.get_model('inventory', 'Inventory')

            product = Product.objects.filter(pk=product_id).first()
            if not product:
                logger.warning(f"[B2B SYNC] Product {product_id} not found in schema '{schema_name}'.")
                return

            total_qty = Inventory.objects.filter(
                product=product
            ).aggregate(s=Sum('quantity'))['s'] or 0

            listing_data = {
                'part_number':   product.part_number,
                'name':          product.name,
                'brand':         getattr(product, 'brand', '') or '',
                'condition':     product.condition,
                'available_qty': total_qty,
                # 🛡️ Only products the merchant opted in to publish (and that
                # are still active) may ever appear in the shared market.
                'publishable':   bool(product.is_b2b_published and product.is_active),
            }
            from inventory.services.inventory_service import InventoryService as _InvSvc
            display = _InvSvc.b2b_display_fields(product)
            # 🐛 [FIX]: صنف اتوافق عليه ورصيده خلص كان بيتشال من السوق ومايرجعش تاني لما
            #    المخزون يرجع (كان محتاج طلب نشر وموافقة من الأول). آخر سعر معتمد من
            #    الإدارة = إذن إنه يرجع لوحده بنفس السعر.
            requests_rel = getattr(product, 'b2b_listing_requests', None)
            last_approved = (requests_rel.filter(status='approved')
                             .exclude(approved_price__isnull=True)
                             .order_by('-reviewed_at', '-pk').values_list('approved_price', flat=True).first()
                             if requests_rel is not None else None)

        # 2. الكتابة في سكيما السوق المركزي (public)
        # 🐛 [FIX]: المهمة كانت بتقرأ product.sale_price (حقل مش موجود) فكانت
        #    بتفشل في كل تغيير مخزون — الكميات في سوق التجار كانت بتفضل قديمة.
        #    ولو اتصلّح السطر ده بس، كانت هتنشر كل منتجات كل تاجر (حتى اللي
        #    ماطلبش نشرها) بسعر التكلفة ومن غير موافقة الإدارة. دلوقتي المهمة
        #    بتحدّث الكمية/الاسم لإعلان موجود ومعتمد فقط، ومابتلمسش السعر
        #    (السعر المعتمد من الإدارة هو اللي يفضل)، وبتشيل الإعلان لو
        #    المخزون خلص أو التاجر لغى النشر.
        with schema_context('public'):
            tenant = Client.objects.filter(schema_name=schema_name).first()
            if not tenant:
                return
            existing = GlobalB2BMarketplace.objects.filter(
                tenant=tenant,
                part_number=listing_data['part_number'],
                condition=listing_data['condition'],
            )
            if not listing_data['publishable'] or listing_data['available_qty'] <= 0:
                removed, _ = existing.delete()
                action = 'removed' if removed else 'skipped'
            else:
                updated = existing.update(
                    product_name=listing_data['name'][:200],
                    brand=listing_data['brand'][:100],
                    available_qty=listing_data['available_qty'],
                    **display,
                )
                # Not listed yet → publishing needs the admin approval flow
                # (B2BListingRequest), never an automatic stock event —
                # except a product the admin already approved before (restock).
                if updated:
                    action = 'updated'
                elif last_approved and last_approved > 0:
                    GlobalB2BMarketplace.objects.create(
                        tenant=tenant,
                        part_number=listing_data['part_number'],
                        condition=listing_data['condition'],
                        product_name=listing_data['name'][:200],
                        brand=listing_data['brand'][:100],
                        wholesale_price=last_approved,
                        available_qty=listing_data['available_qty'],
                        **display,
                    )
                    action = 'relisted'
                else:
                    action = 'skipped'

        AgentEventBus.set_agent_state(
            'b2b_marketplace_sync_task', schema=schema_name,
            state={'last_product_id': product_id, 'action': action}
        )
        logger.info(
            f"🌐 [B2B SYNC TASK] P/N {listing_data['part_number']} "
            f"{action} in global market. Schema: {schema_name}"
        )
        return action

    try:
        return run_agent_safely(
            agent_name='b2b_marketplace_sync_task',
            func=_execute,
            payload={'schema': schema_name, 'product_id': product_id},
            schema=schema_name,
            failure_threshold=3,
            reraise=True,
        )
    except Exception as exc:
        logger.warning(f"⚠️ [B2B SYNC TASK] Retrying ({self.request.retries}/3)… {exc}")
        raise self.retry(exc=exc)


# =====================================================================
# 🗑️ 5. وكيل حذف المنتج من سوق B2B (B2B Marketplace Remove Task)
# =====================================================================

@shared_task(bind=True, max_retries=3, default_retry_delay=30, name='clients.tasks.async_remove_b2b_marketplace_product')
def async_remove_b2b_marketplace_product(self, schema_name: str, part_number: str, condition: str):
    """
    يُزيل منتجاً من GlobalB2BMarketplace عند حذف سجل المخزون كلياً.
    يُستدعى من post_delete signal في inventory/signals.py.
    """
    def _execute():
        from django_tenants.utils import schema_context
        from clients.models import GlobalB2BMarketplace

        with schema_context('public'):
            deleted_count, _ = GlobalB2BMarketplace.objects.filter(
                tenant__schema_name=schema_name,
                part_number=part_number,
                condition=condition,
            ).delete()

        AgentEventBus.set_agent_state(
            'b2b_marketplace_remove_task', schema=schema_name,
            state={'part_number': part_number, 'deleted': deleted_count}
        )
        logger.info(
            f"🛑 [B2B REMOVE TASK] Removed {deleted_count} listing(s) for "
            f"P/N '{part_number}' from schema '{schema_name}'."
        )

    try:
        return run_agent_safely(
            agent_name='b2b_marketplace_remove_task',
            func=_execute,
            payload={'schema': schema_name, 'part_number': part_number, 'condition': condition},
            schema=schema_name,
            failure_threshold=3,
            reraise=True,
        )
    except Exception as exc:
        raise self.retry(exc=exc)


# =====================================================================
# 🤖 6. وكيل الترسية الذكية للمزادات (AI Bidding Award Agent)
# =====================================================================

@shared_task(bind=True, max_retries=2, default_retry_delay=60, name='clients.tasks.process_ai_bidding_award')
def process_ai_bidding_award(self, bid_id: int):
    """
    يُشغِّله الـ Ecosystem Watchdog عند انتهاء وقت مزاد مفتوح.
    يطبق خوارزمية ترسية AI:
        1. يُرتِّب العروض حسب السعر + درجة الثقة (ai_trust_score)
        2. يُرسي المزاد على أفضل عرض
        3. يجمّد ثمن البضاعة (Escrow) من محفظة المشتري ويُرسل إشعارات

    Pipeline: Watchdog → هذه المهمة → trigger_escrow_hold → إشعار B2B
    (التحرير للبائع بيحصل بعد استلام البضاعة — مش هنا.)
    """
    def _execute():
        from django_tenants.utils import schema_context
        from clients.models import BlindBiddingRequest, BidOffer, Client

        with schema_context('public'):
            bid = BlindBiddingRequest.objects.select_related('buyer').get(pk=bid_id)

            if bid.status not in ('awarding', 'open'):
                logger.info(f"[AI BIDDING AWARD] Bid #{bid_id} already processed (status={bid.status}).")
                return

            offers = BidOffer.objects.filter(
                bidding_request=bid
            ).select_related('seller').order_by('offer_price')

            if not offers.exists():
                bid.status = 'cancelled'
                bid.save(update_fields=['status'])
                logger.info(f"[AI BIDDING AWARD] Bid #{bid_id}: no offers → cancelled.")
                return

            # ── Scoring Algorithm ──────────────────────────────────
            # Score = 100 - price_rank_score + trust_bonus
            # Lower price = better rank; higher trust = bonus points
            scored_offers = []
            min_price = float(offers.first().offer_price)

            for offer in offers:
                price_score  = (float(offer.offer_price) / max(min_price, 1)) * 50
                trust_score  = getattr(offer.seller, 'ai_trust_score', 50) * 0.5
                final_score  = trust_score - price_score + 100
                scored_offers.append((final_score, offer))

            scored_offers.sort(key=lambda x: x[0], reverse=True)
            winning_score, winning_offer = scored_offers[0]

            # 🐛 [FIX]: كانت بتحط الحالة 'completed' وبعدين تنادي
            #    trigger_release_to_seller اللي بيشترط 'shipped' → ValidationError
            #    دايماً والمهمة كلها تفشل. وحتى لو نجحت كانت هتحرّر فلوس لسه
            #    ماتجمّدتش ولا البضاعة اتشحنت. الترسية الصح = تجميد ثمن البضاعة
            #    من محفظة المشتري (escrow_held)، والتحرير بيحصل بعد استلام
            #    البضاعة (فاتورة المشتريات أو الأدمن).
            with transaction.atomic():
                bid.status        = 'awarding'
                bid.winner        = winning_offer.seller
                bid.winning_price = winning_offer.offer_price
                bid.save(update_fields=['status', 'winner', 'winning_price'])
                BidOffer.objects.filter(bidding_request=bid).update(is_winner=False)
                BidOffer.objects.filter(pk=winning_offer.pk).update(is_winner=True)

            try:
                with transaction.atomic():
                    bid.trigger_escrow_hold()
            except ValidationError as hold_exc:
                # رصيد المشتري مش كفاية — المزاد يفضل 'awarding' لحد ما يشحن محفظته.
                logger.warning(
                    f"⚠️ [AI BIDDING AWARD] Bid #{bid_id}: escrow hold pending — {hold_exc}"
                )

            # إشعار البائع الفائز (عبر Celery)
            from celery import current_app
            try:
                current_app.send_task(
                    'clients.tasks.async_welcome_bot_task',
                    args=[
                        winning_offer.seller.name,
                        getattr(winning_offer.seller, 'phone', ''),
                        'parts_trader',
                        f"تهانينا! فزت بمزاد #{bid_id} بسعر {winning_offer.offer_price} جنيه.",
                        '',
                    ],
                )
            except Exception as notif_exc:
                logger.warning(f"⚠️ [AI BIDDING AWARD] Notification failed: {notif_exc}")

            AgentEventBus.set_agent_state(
                'ai_bidding_award_agent', schema='public',
                state={
                    'bid_id':        bid_id,
                    'winner_schema': winning_offer.seller.schema_name,
                    'price':         float(winning_offer.offer_price),
                    'score':         winning_score,
                }
            )
            AgentEventBus.push_pipeline_event(
                'bid_awarded',
                data={'bid_id': bid_id, 'winner': winning_offer.seller.schema_name},
                schema='public',
            )
            logger.info(
                f"⚖️ [AI BIDDING AWARD] Bid #{bid_id} awarded to "
                f"'{winning_offer.seller.schema_name}' at {winning_offer.offer_price} EGP "
                f"(AI score: {winning_score:.1f})."
            )

    try:
        return run_agent_safely(
            agent_name='ai_bidding_award_agent',
            func=_execute,
            payload={'bid_id': bid_id},
            schema='public',
            failure_threshold=3,
            reraise=True,
        )
    except Exception as exc:
        logger.error(f"🔴 [AI BIDDING AWARD] Retrying ({self.request.retries}/2)… {exc}")
        raise self.retry(exc=exc)


# =====================================================================
# 💬 4. تنظيف محادثات التصميم المهجورة (Stale Design-Chat Sweeper)
# =====================================================================
# Periodic — schedule via celery beat (e.g. every 15 min). Mass-UPDATEs
# idle planning/generated/refining conversations to 'abandoned' so the
# resume banner doesn't surface dead shells and the lock column stays
# clean. The actual logic lives in clients.services.design_chat —
# this wrapper exists only so beat can call it without importing Django
# management commands.
# =====================================================================
@shared_task(name='clients.tasks.cleanup_stale_design_conversations')
def cleanup_stale_design_conversations(idle_minutes: int | None = None):
    """Sweep stale design-chat sessions → 'abandoned'.

    Args:
        idle_minutes: override settings.DESIGN_CHAT_IDLE_MINUTES if you want
                      a different cutoff for this run (rarely useful — leave
                      None for the default 60-minute window).

    Returns the service's audit dict so beat logs / Flower see the counts:
      {'inspected', 'abandoned', 'cutoff', 'dry_run', 'by_stage'}.

    Safe under feature flag: if DESIGN_CHAT_ENABLED is False the query
    still runs but finds nothing (table either empty or already swept).
    No behavioural side effect — kept as a no-op rather than a hard skip
    so re-enabling the flag doesn't leave a backlog to clear.
    """
    from django.conf import settings as _settings
    from clients.services.design_chat import prune_stale_conversations

    try:
        result = prune_stale_conversations(
            idle_minutes=idle_minutes,
            dry_run=False,
        )
    except Exception as exc:
        logger.error(f"🔴 [DESIGN CHAT SWEEP] failed: {exc}", exc_info=True)
        return {'error': str(exc), 'abandoned': 0}

    if result.get('abandoned'):
        logger.info(
            f"🧹 [DESIGN CHAT SWEEP] abandoned={result['abandoned']} "
            f"by_stage={result['by_stage']} cutoff={result['cutoff']}"
        )
    return result

# ─────────────────────────────────────────────────────────────────────
# 🔐 OBD device security — replay-protection nonce cleanup
# ─────────────────────────────────────────────────────────────────────
@shared_task(name='clients.tasks.purge_obd_device_nonces')
def purge_obd_device_nonces(retention_seconds: int = 900):
    """Delete OBDDeviceNonce rows older than `retention_seconds`.

    The nonce table only needs to remember entries inside the largest active
    replay window (default 300s). We keep 3× that as a safety margin so a
    misconfigured device with a wider window can't accidentally accept a
    replay. Runs every 5 minutes via Celery Beat — see CELERY_BEAT_SCHEDULE.
    """
    from clients.obd_device_models import OBDDeviceNonce

    try:
        deleted = OBDDeviceNonce.purge_older_than(seconds=retention_seconds)
    except Exception as exc:
        logger.error(f"🔴 [OBD NONCE PURGE] failed: {exc}", exc_info=True)
        return {'error': str(exc), 'deleted': 0}

    if deleted:
        logger.info(f"🧹 [OBD NONCE PURGE] deleted={deleted} "
                    f"retention={retention_seconds}s")
    return {'deleted': deleted, 'retention_seconds': retention_seconds}


# ─────────────────────────────────────────────────────────────────────
# 🚗 P2P Parts Marketplace — auto-release escrow after warranty expires
# ─────────────────────────────────────────────────────────────────────
@shared_task(name='clients.tasks.release_expired_parts_escrow')
def release_expired_parts_escrow():
    """Release escrow for delivered part orders whose warranty has expired.

    Iterates ``PartOrder`` rows with ``status='delivered'`` and
    ``warranty_ends_at`` in the past, moves them to ``released`` and notifies
    the seller. Runs hourly via Celery Beat — see CELERY_BEAT_SCHEDULE.
    """
    try:
        from clients.views.parts_marketplace_views import auto_release_expired_warranties
        n = auto_release_expired_warranties()
    except Exception as exc:
        logger.error(f"🔴 [PARTS ESCROW RELEASE] failed: {exc}", exc_info=True)
        return {'error': str(exc), 'released': 0}
    if n:
        logger.info(f"💰 [PARTS ESCROW RELEASE] released={n} orders")
    return {'released': n}


@shared_task(name='clients.tasks.expire_stale_parts_orders')
def expire_stale_parts_orders():
    """Cancel abandoned checkouts, expire old wanted requests, auto-confirm
    stale deliveries and refund orders the seller never shipped.

    Without this, a buyer who opened checkout and walked away (or whose
    Vodafone-Cash receipt was never uploaded) kept the listing ``reserved``
    forever — nobody else could buy it. Runs every 15 min via Celery Beat.
    """
    try:
        from marketplace_b2b.services.parts_orders import (
            auto_confirm_stale_deliveries, expire_stale_orders,
            expire_wanted_requests, refund_unshipped_orders,
        )
        orders = expire_stale_orders()
        wanted = expire_wanted_requests()
        delivered = auto_confirm_stale_deliveries()
        refunded = refund_unshipped_orders()
    except Exception as exc:
        logger.error(f"🔴 [PARTS EXPIRY] failed: {exc}", exc_info=True)
        return {'error': str(exc), 'orders': 0, 'wanted': 0}
    result = {'orders': orders, 'wanted': wanted, 'auto_delivered': delivered, 'auto_refunded': refunded}
    if any(result.values()):
        logger.info(f"⌛ [PARTS EXPIRY] {result}")
    return result


@shared_task(name='clients.tasks.close_stale_tender_requests')
def close_stale_tender_requests():
    """🛍️ السوق المفتوح: يقفل الطلبات اللي مدتها خلصت، ويفكّر العميل يقيّم التاجر، ويقفل
    الطلبات المقبولة القديمة «مكتمل». كل ساعة.

    🐛 [FIX — دورة ناقصة]: انتهاء الطلبات المفتوحة كان بيحصل بس لما حد يفتح صفحة السوق،
    والطلب المقبول من غير تقييم كان بيفضل «مقبول» للأبد.
    """
    try:
        from clients.views.marketplace_core_views import _expire_overdue_requests
        from marketplace_c2c.services.tenders import close_stale_accepted_requests
        expired = _expire_overdue_requests()
        result = close_stale_accepted_requests()
    except Exception as exc:
        logger.error(f"🔴 [TENDERS] failed: {exc}", exc_info=True)
        return {'error': str(exc)}
    result['expired'] = expired
    return result


# ─────────────────────────────────────────────────────────────────────
# 🎨 Design persistence — async fallback when inline persist fails
# ─────────────────────────────────────────────────────────────────────
@shared_task(
    bind=True, max_retries=5,
    default_retry_delay=60,           # 1m, then 2m, 4m, 8m, 16m via autoretry
    name='clients.tasks.persist_design_image_async',
)
def persist_design_image_async(self, design_pk: int):
    """Async fallback: re-persist a CustomerDesign whose inline persist failed.

    The synchronous path in design_chat_views catches a RuntimeError and
    enqueues this task with the original (still-temporarily-valid) provider
    URL stored on the row. We download, generate WebP variants, and update
    the row in place.

    Idempotent: if `image_persisted_at` is already set, returns early — beat
    schedulers and manual reruns won't double-persist.
    """
    from clients.models import CustomerDesign
    from clients.services.design_persistence import persist_image_with_variants

    try:
        design = CustomerDesign.objects.get(pk=design_pk)
    except CustomerDesign.DoesNotExist:
        logger.warning(f"[ASYNC PERSIST] design #{design_pk} vanished — nothing to do")
        return {'status': 'gone'}

    if design.image_persisted_at:
        return {'status': 'already_persisted'}

    try:
        result = persist_image_with_variants(
            request=None,
            customer=design.customer,
            provider_image_url=design.image_url,
            prefix='design_chat',
        )
    except RuntimeError as exc:
        # Provider URL probably expired between sync-failure and this task
        # firing. Retry with backoff; Celery surfaces final failure to DLQ.
        logger.warning(f"[ASYNC PERSIST] #{design_pk} fetch failed: {exc}")
        raise self.retry(exc=exc)

    design.image_url = result['image_url'][:600]
    design.image_thumb_url = (result['thumb_url'] or '')[:600]
    design.image_preview_url = (result['preview_url'] or '')[:600]
    design.image_persisted_at = timezone.now()
    if result['size_bytes'] is not None:
        design.image_size_bytes = result['size_bytes']
    design.save(update_fields=[
        'image_url', 'image_thumb_url', 'image_preview_url',
        'image_persisted_at', 'image_size_bytes',
    ])
    logger.info(f"[ASYNC PERSIST] #{design_pk} recovered via async retry")
    return {'status': 'persisted', 'design_pk': design_pk}


# ─────────────────────────────────────────────────────────────────────
# 🧹 Design storage — daily self-healing audit
# ─────────────────────────────────────────────────────────────────────
@shared_task(name='clients.tasks.audit_design_storage_daily')
def audit_design_storage_daily():
    """Run the storage audit as a periodic safety net.

    Catches anything the sync + async paths missed: ephemeral URLs that
    slipped through (e.g. Celery worker was down), or variant backfills
    for legacy rows. Idempotent — already-persisted rows are skipped by
    the underlying service.

    Bounded by `limit=200` per job so a backlog can't melt the worker.
    Returns the call's audit counts for beat logs / Flower visibility.
    """
    from io import StringIO
    from django.core.management import call_command

    out = {'repair': '', 'backfill': '', 'error': None}
    try:
        buf = StringIO()
        call_command(
            'audit_design_storage', repair=True, flag_broken=True,
            limit=200, stdout=buf,
        )
        out['repair'] = buf.getvalue()[-500:]

        buf = StringIO()
        call_command(
            'audit_design_storage', backfill_variants=True,
            limit=200, stdout=buf,
        )
        out['backfill'] = buf.getvalue()[-500:]
    except Exception as exc:
        logger.error(f"🔴 [DESIGN STORAGE AUDIT] failed: {exc}", exc_info=True)
        out['error'] = str(exc)

    return out


# =====================================================================
# 🔌 Wix integration — periodic product push + order pull
# =====================================================================

@shared_task(name='clients.tasks.wix_sync_all')
@skip_if_disabled('wix')   # 🧩 الموديول مقفول من لوحة المالك ⇒ المهمة بتقف
def wix_sync_all():
    """يزامن كل روابط Wix النشطة (منتجات + طلبات). بيتجدول دورياً."""
    from clients.models import WixConnection
    from clients.services import wix_sync

    conns = WixConnection.objects.filter(is_active=True, last_test_ok=True)
    out = {'connections': 0, 'products': 0, 'orders': 0}
    for conn in conns:
        out['connections'] += 1
        try:
            if conn.sync_products:
                r = wix_sync.push_products(conn)
                out['products'] += r.get('created', 0) + r.get('updated', 0)
            if conn.sync_orders:
                r = wix_sync.pull_orders(conn)
                out['orders'] += r.get('imported', 0)
        except Exception as exc:
            logger.exception('[WIX sync_all] conn=%s failed: %s', conn.pk, exc)
    logger.info('🔌 [WIX sync_all] %s', out)
    return out


@shared_task(name='clients.tasks.wix_sync_one')
def wix_sync_one(connection_id, mode='both'):
    """يزامن ربط Wix واحد عند الطلب (من زرار السوبر أدمن)."""
    from clients.models import WixConnection
    from clients.services import wix_sync

    conn = WixConnection.objects.filter(pk=connection_id).first()
    if conn is None:
        return {'error': 'connection_not_found'}
    out = {}
    if mode in ('both', 'products') and conn.sync_products:
        out['products'] = wix_sync.push_products(conn)
    if mode in ('both', 'orders') and conn.sync_orders:
        out['orders'] = wix_sync.pull_orders(conn)
    return out


# ─────────────────────────────────────────────────────────────────────
# 🩺 علاج/تنبيه الأخطاء التلقائي (المستوى ٢) + بوت التصليح (المستوى ٣)
#    clients/services/error_autoheal.py و clients/services/autofix.py
# ─────────────────────────────────────────────────────────────────────
@shared_task(name='clients.tasks.send_error_alert', ignore_result=True)
def send_error_alert(error_id, reasons):
    """إيميل للمالك (SUPPORT_INBOX_EMAIL): المشكلة فين بالظبط + ليه بننبّه."""
    from django.conf import settings
    from django.core.mail import send_mail
    from django_tenants.utils import schema_context
    from clients.models import SystemErrorLog
    from clients.services.error_autoheal import alert_text
    with schema_context('public'):
        err = SystemErrorLog.objects.filter(pk=error_id).first()
        if err is None:
            return
        subject, body = alert_text(err, list(reasons))
    to = getattr(settings, 'SUPPORT_INBOX_EMAIL', '') or settings.DEFAULT_FROM_EMAIL
    send_mail(subject, body, settings.DEFAULT_FROM_EMAIL, [to], fail_silently=True)


@shared_task(name='clients.tasks.request_error_autofix', ignore_result=True)
def request_error_autofix(error_id):
    from django_tenants.utils import schema_context
    from clients.models import SystemErrorLog
    from clients.services import autofix
    with schema_context('public'):
        err = SystemErrorLog.objects.filter(pk=error_id).first()
        if err is not None:
            ok, msg = autofix.dispatch(err)
            logger.info("autofix error#%s: %s %s", error_id, ok, msg)


@shared_task(name='clients.tasks.autoclose_stale_errors', ignore_result=True)
def autoclose_stale_errors():
    from django_tenants.utils import schema_context
    from clients.services.error_autoheal import autoclose_stale
    with schema_context('public'):
        n = autoclose_stale()
    logger.info("autoclose_stale_errors: closed %s", n)
    return n


@shared_task(name='clients.tasks.ops_health_check', ignore_result=True)
def ops_health_check():
    """🚨 فحص الداتابيز/الكاش/الهارد/الذاكرة وإيميل لصاحب المنصة لو حاجة اتدهورت."""
    from django_tenants.utils import schema_context
    from clients.services.ops_alerts import run_ops_health_check
    with schema_context('public'):
        return run_ops_health_check()


@shared_task(name='clients.tasks.send_daily_owner_summaries')
def send_daily_owner_summaries():
    """📲📧 ملخص اليوم لمالك كل شركة شغالة على واتساب والإيميل (9 بالليل) — بس لو حصل شغل النهارده.
    كل قناة ليها مفتاح لوحدها: daily_summary_whatsapp / daily_summary_email."""
    from django.conf import settings as _s
    from django.core.mail import EmailMultiAlternatives
    from django.db.models import Q
    from django_tenants.utils import schema_context
    from clients.models import Client
    from clients.services.daily_owner_summary import build_summary, summary_email_html
    from clients.services.whatsapp_notify import send_platform_whatsapp
    template = getattr(_s, 'WHATSAPP_DAILY_SUMMARY_TEMPLATE', '')
    sent = {'whatsapp': 0, 'email': 0}
    tenants = (Client.objects.exclude(schema_name='public')
               .filter(is_deleted=False, status__in=('active', 'trial'))
               .filter(Q(daily_summary_whatsapp=True) & ~Q(phone='') | Q(daily_summary_email=True) & Q(email__contains='@')))
    for tenant in tenants:
        try:
            from erp_core.localization import in_tenant_time
            with schema_context(tenant.schema_name), in_tenant_time(tenant):   # 🕰️ «النهارده» بتاعهم
                summary = build_summary(tenant)
            if summary is None:
                continue
            if tenant.daily_summary_whatsapp and tenant.phone:
                if send_platform_whatsapp(tenant.phone, country=getattr(tenant, 'country', 'EG') or 'EG',
                                          template=template, params=summary['params'] if template else (),
                                          text='' if template else summary['text']):
                    sent['whatsapp'] += 1
            if tenant.daily_summary_email and tenant.email and '@' in tenant.email:
                msg = EmailMultiAlternatives(summary['subject'], summary['text'], _s.DEFAULT_FROM_EMAIL,
                                             [tenant.email])
                msg.attach_alternative(summary_email_html(tenant, summary), 'text/html')
                if msg.send(fail_silently=True):
                    sent['email'] += 1
        except Exception:   # noqa: BLE001 — شركة واحدة مابتوقفش الباقي
            logger.exception('[DAILY SUMMARY] failed for %s', tenant.schema_name)
    logger.info('[DAILY SUMMARY] sent %s', sent)
    return sent


@shared_task(name='clients.tasks.send_trial_end_offers')
def send_trial_end_offers():
    """⏳ إيميل (وواتساب لو متظبط) «اشترك قبل ما التجربة تخلص» — مرة واحدة قبل النهاية بيومين."""
    from datetime import timedelta
    from django.conf import settings as _s
    from django.core.mail import send_mail
    from django.utils import timezone
    from clients.models import Client
    from clients.services.trial_offer import OFFER_DAYS, offer_for
    from clients.services.whatsapp_notify import send_platform_whatsapp
    target = timezone.localdate() + timedelta(days=OFFER_DAYS)
    base = getattr(_s, 'BASE_DOMAIN', 'mousstec.com')
    sent = 0
    for tenant in Client.objects.exclude(schema_name='public').filter(
            is_deleted=False, status='trial', trial_ends_at=target):
        try:
            offer = offer_for(tenant)
            if offer is None:
                continue
            link = f"https://{tenant.schema_name.replace('_', '-')}.{base}{offer['url']}"
            if offer['percent']:
                head = f"تجربتك في Mouss Tec بتخلص بعد {OFFER_DAYS} يوم — اشترك دلوقتي بخصم {offer['percent']}% (ليك انت بس)."
            else:
                head = f"تجربتك في Mouss Tec بتخلص بعد {OFFER_DAYS} يوم — اشترك عشان شغلك مايقفش."
            body = (f"أهلاً {tenant.owner_name},\n\n{head}\n"
                    f"بياناتك كلها (الأصناف والفواتير والعملاء) زي ما هي.\n\n"
                    f"{'كود الخصم: ' + offer['code'] + chr(10) if offer['code'] else ''}"
                    f"اشترك من هنا: {link}\n\n— فريق Mouss Tec")
            if tenant.email and '@' in tenant.email:
                if send_mail(f"⏳ تجربتك بتخلص بعد {OFFER_DAYS} يوم — {tenant.name}", body,
                             _s.DEFAULT_FROM_EMAIL, [tenant.email], fail_silently=True):
                    sent += 1
            if tenant.phone:
                send_platform_whatsapp(tenant.phone, country=getattr(tenant, 'country', 'EG') or 'EG', text=body)
        except Exception:   # noqa: BLE001 — شركة واحدة مابتوقفش الباقي
            logger.exception('[TRIAL OFFER] failed for %s', tenant.schema_name)
    logger.info('[TRIAL OFFER] sent %s', sent)
    return sent


@shared_task(name='clients.tasks.purge_screen_recordings')
def purge_screen_recordings():
    """🎥 مسح تسجيلات الشاشة الأقدم من مدة الحفظ (يومياً)."""
    from clients.views.screen_recording_views import purge_old_sessions
    return purge_old_sessions()


def _tenant_link(tenant, path):
    dom = next((d.domain for d in tenant.domains.all() if d.is_primary), None) or \
        next((d.domain for d in tenant.domains.all()), None)
    return f'https://{dom}{path}' if dom else ''


def _notify_tenant(tenant, subject, line, link, tpl_setting='MARKETPLACE_REQUEST_WHATSAPP_TEMPLATE'):
    """إيميل + واتساب (من رقم المنصة) لشركة مشتركة — مابيوقّعش المهمة لو فشل."""
    from django.core.mail import send_mail

    from clients.services.whatsapp_notify import send_platform_whatsapp
    if tenant.email:
        try:
            send_mail(subject, f'أهلاً {tenant.name}،\n\n{line}\n\n{link}\n\n— السوق المفتوح | Mouss Tec',
                      settings.DEFAULT_FROM_EMAIL, [tenant.email], fail_silently=True)
        except Exception:  # noqa: BLE001
            logger.exception('[MARKETPLACE NOTIFY] email failed for %s', tenant.schema_name)
    if tenant.phone and getattr(settings, 'WHATSAPP_ACCESS_TOKEN', '') and \
            getattr(settings, 'WHATSAPP_PHONE_NUMBER_ID', ''):
        tpl = getattr(settings, tpl_setting, '')
        send_platform_whatsapp(tenant.phone, template=tpl, params=(tenant.name, line, link),
                               text='' if tpl else f'🛒 Mouss Tec\n{tenant.name}، {line}\n{link}')


@shared_task(ignore_result=True)
def notify_merchant_offer_accepted(offer_id):
    """✅ العميل قبل عرض الشركة ⇒ إيميل + واتساب فوراً عشان تكلّمه (العميل بيتقاله «التاجر هيتواصل معاك»)."""
    from clients.models import TenderOffer
    offer = (TenderOffer.objects.select_related('merchant', 'seller', 'service_request', 'service_request__customer')
             .prefetch_related('merchant__domains').filter(pk=offer_id, status='accepted').first())
    if offer is None:
        return False
    req, cust = offer.service_request, offer.service_request.customer
    who = cust.company_name or cust.full_name
    line = (f'🎉 {who} قبل عرضك ({offer.price:g} ج.م) على «{req.title[:100]}» — '
            f'كلّمه دلوقتي على {cust.phone} عشان تقفلوا الصفقة.')
    if offer.seller_id:
        # 🏪 بائع السوق مالوش لوحة شركة — واتساب + إيميل على بياناته، واللينك لوحة البائع
        from clients.services.market_seller import notify_seller
        notify_seller(offer.seller, f'Mouss Tec — عرضك اتقبل: {req.title[:80]}', line, '/marketplace/seller/')
        return True
    link = _tenant_link(offer.merchant, '/marketplace/merchant/feed/')
    _notify_tenant(offer.merchant, f'Mouss Tec — عرضك اتقبل: {req.title[:80]}', line, link)
    return True


@shared_task(ignore_result=True)
def notify_merchants_new_request(request_code, tenant_ids):
    """🔔 طلب عميل اتنشر في السوق المفتوح ⇒ إيميل + واتساب لكل شركة في القطاع، بلينك يفتح فورم العرض."""
    from django.core.mail import send_mail

    from clients.models import Client, ServiceRequest
    from clients.services.whatsapp_notify import send_platform_whatsapp

    req = ServiceRequest.objects.filter(request_code=request_code, status='open').first()
    if req is None:
        return 0
    budget = f" — الميزانية حتى {req.max_budget:g} ج.م" if req.max_budget else ''
    line = f'طلب جديد في السوق المفتوح: «{req.title[:120]}»{budget} — قدّم عرضك قبل غيرك.'
    has_wa = bool(getattr(settings, 'WHATSAPP_ACCESS_TOKEN', '') and getattr(settings, 'WHATSAPP_PHONE_NUMBER_ID', ''))
    tpl = getattr(settings, 'MARKETPLACE_REQUEST_WHATSAPP_TEMPLATE', '')
    sent = 0
    for tenant in Client.objects.filter(pk__in=tenant_ids, is_active=True).prefetch_related('domains'):
        dom = next((d.domain for d in tenant.domains.all() if d.is_primary), None) or \
            next((d.domain for d in tenant.domains.all()), None)
        if not dom:
            continue
        link = f'https://{dom}/marketplace/merchant/feed/?req={req.request_code}'
        if tenant.email:
            try:
                send_mail(f'Mouss Tec — طلب جديد: {req.title[:80]}',
                          f'أهلاً {tenant.name}،\n\n{line}\n\nافتح الطلب وقدّم عرضك: {link}\n\n— السوق المفتوح | Mouss Tec',
                          settings.DEFAULT_FROM_EMAIL, [tenant.email], fail_silently=True)
            except Exception:  # noqa: BLE001
                logger.exception('[MARKETPLACE NOTIFY] email failed for %s', tenant.schema_name)
        if has_wa and tenant.phone:
            send_platform_whatsapp(tenant.phone, template=tpl, params=(tenant.name, line, link),
                                   text='' if tpl else f'🛒 Mouss Tec\n{tenant.name}، {line}\n{link}')
        sent += 1
    return sent


# 📈 بورصة أسعار المطابع — التاسك متعرّفة هناك، والـ import ده عشان الـ worker يسجّلها
from clients.services.price_board import send_daily_price_reminders  # noqa: E402, F401
