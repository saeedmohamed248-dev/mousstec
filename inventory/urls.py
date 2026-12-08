from django.urls import path, include
from django.views.decorators.cache import cache_page # 🚀 ابتكار: Edge Route Caching
from django.views.decorators.csrf import csrf_exempt
from django.contrib.auth.views import LogoutView
from . import views
from . import views_lightning
from . import views_tech
from . import views_hr
from . import views_staff
from . import views_transfers
from . import views_stock_count
from . import views_purchase_orders
from . import views_eta
from . import views_serials
from .api_obd import ReceiveOBDDataView
from .views.fixit_webhook import fixit_order_webhook
from .views.fixit_returns import (
    fixit_return_verify_webhook,
    fingerprint_dispatch_view,
    verify_return_view,
)
from .views import disassembly as disassembly_views

# 🆕 ابتكار تنظيمي موحد: تحديد اسم التطبيق لتجنب تداخل المسارات (Namespacing)
app_name = 'inventory'

urlpatterns = [
    # =====================================================================
    # 📊 1. واجهات المستخدم الرئيسية للفرع (Dashboards & Experiences)
    # =====================================================================
    path('dashboard/', views.branch_dashboard, name='dashboard'),

    # 🏢 لوحة الفرع الرئيسي — أداء كل فرع على حدة (أدمن/مدير الشركة)
    path('head-office/', views.head_office_dashboard, name='head_office'),

    # 👤 صفحة الموظف: دوره وعمولته وحد الخصم
    path('my-account/', views.my_account, name='my_account'),

    # 💸 Commission payout dashboard (DMS Backlog #5)
    path('commissions/', views.commission_dashboard, name='commission_dashboard'),

    # 🚪 Tenant logout — يستخدم Django's LogoutView وبيرجع للـ tenant-aware
    # login بدل ما العميل يلاقي نفسه في Django admin login.
    # 🐛 [Issue follow-up]: الـ template كان عنده /secure-portal/logout/ اللي
    # بيرجع لـ /secure-portal/login/ — الموظف العادي (مش staff) ميقدرش يرجع.
    path('logout/', LogoutView.as_view(next_page='/login/'), name='logout'),

    # 🏦 Bank Reconciliation UI
    path('bank-reconciliation/', views.bank_reconciliation_dashboard, name='bank_reconciliation'),
    path('bank-reconciliation/<int:statement_id>/', views.bank_reconciliation_detail, name='bank_reconciliation_detail'),
    
    # 🔗 مسار الجولة السحابية (مُكيش لمدة 15 دقيقة لتخفيف الضغط - Zero-DB Hit)
    path('solutions-tour/', cache_page(60 * 15)(views.solutions_tour), name='solutions_tour'),

    # 🛒 سوق B2B التفاعلي — بحث حي في السوق المركزي للقطع والمزادات
    path('b2b-market/', views.b2b_marketplace, name='b2b_marketplace'),
    path('b2b-market/request/', views.b2b_request_create, name='b2b_request_create'),
    path('b2b-market/requests/', views.b2b_requests_page, name='b2b_requests'),
    path('b2b-market/requests/<int:pk>/respond/', views.b2b_request_respond, name='b2b_request_respond'),
    
    # 🚀 واجهة الكاشير السريعة (Point of Sale - Zero Latency)
    path('pos/', views.pos_interface, name='pos_interface'),

    # ⚡ Lightning POS — walk-in retail spare parts (no vehicle, no maintenance)
    path('lightning-pos/', views_lightning.lightning_pos, name='lightning_pos'),
    path('lightning-pos/search/', views_lightning.product_quick_search, name='lightning_pos_search'),
    path('lightning-pos/checkout/', views_lightning.lightning_pos_checkout, name='lightning_pos_checkout'),

    # 📦 Quick Product Entry — product + starting stock in one form
    path('quick-product/', views_lightning.quick_product_entry, name='quick_product'),
    path('quick-product/create/', views_lightning.quick_product_create, name='quick_product_create'),
    # 📦 إضافة أصناف بالجملة (كذا صنف مرّة واحدة)
    path('bulk-product/', views_lightning.bulk_product_entry, name='bulk_product'),
    path('bulk-product/create/', views_lightning.bulk_product_create, name='bulk_product_create'),
    # 🤖 تحميل مخزون بالتصوير/Excel مع مراجعة قبل الحفظ
    path('inventory/import/', views_lightning.inventory_import, name='inventory_import'),
    path('inventory/import/extract/', views_lightning.inventory_import_extract, name='inventory_import_extract'),
    path('inventory/import/save/', views_lightning.inventory_import_save, name='inventory_import_save'),
    # 📸 معرض صور المنتج
    path('products/<int:pk>/', views_lightning.product_detail, name='product_detail'),
    path('products/<int:pk>/edit/', views_lightning.product_edit, name='product_edit'),
    path('products/bulk-images/', views_lightning.product_bulk_images, name='product_bulk_images'),
    # 📸🤖 رفع صور بالترتيب + مراجعة بالذكاء الاصطناعي (بدون تسمية بأرقام القطع)
    path('products/bulk-images-smart/', views_lightning.bulk_images_smart, name='bulk_images_smart'),
    path('products/photo-intake/', views_lightning.photo_intake, name='photo_intake'),
    path('products/photo-intake/analyze/', views_lightning.photo_intake_analyze, name='photo_intake_analyze'),
    path('products/bulk-images-smart/targets/', views_lightning.bulk_images_smart_targets, name='bulk_images_smart_targets'),
    path('products/bulk-images-smart/review-one/', views_lightning.bulk_images_smart_review_one, name='bulk_images_smart_review_one'),
    path('products/bulk-images-smart/save/', views_lightning.bulk_images_smart_save, name='bulk_images_smart_save'),
    path('products/<int:pk>/gallery/', views_lightning.product_gallery, name='product_gallery'),
    path('products/<int:pk>/prices/', views_lightning.product_prices_update, name='product_prices_update'),
    path('products/<int:pk>/gallery/upload/', views_lightning.product_gallery_upload, name='product_gallery_upload'),
    path('products/<int:pk>/gallery/<int:image_id>/primary/', views_lightning.product_image_primary, name='product_image_primary'),
    path('products/<int:pk>/gallery/<int:image_id>/delete/', views_lightning.product_image_delete, name='product_image_delete'),

    # 📋 Job Card (Repair Order) — single-screen customer + vehicle + parts + services + DVI
    path('job-card/', views_lightning.job_card_create, name='job_card_create'),
    path('job-card/customers/', views_lightning.customer_search, name='job_card_customer_search'),
    path('job-card/save/', views_lightning.job_card_save, name='job_card_save'),

    # 💸 Quick Expense — record outgoing daily expenses against a treasury
    path('expense/', views_lightning.quick_expense, name='quick_expense'),
    path('expense/create/', views_lightning.quick_expense_create, name='quick_expense_create'),
    path('expenses/', views_lightning.expense_list, name='expense_list'),
    path('expenses/<int:pk>/edit/', views_lightning.expense_edit, name='expense_edit'),
    path('expenses/<int:pk>/delete/', views_lightning.expense_delete, name='expense_delete'),

    # 📊 Modern list views (replace Django admin changelist for daily ops)
    path('products/import/', views_lightning.product_import, name='product_import'),
    path('treasuries/', views_lightning.treasury_list, name='treasury_list'),
    path('treasuries/create/', views_lightning.treasury_create, name='treasury_create'),
    path('treasuries/<int:pk>/', views_lightning.treasury_detail, name='treasury_detail'),
    path('treasuries/<int:pk>/movement/', views_lightning.treasury_movement, name='treasury_movement'),
    path('treasuries/<int:pk>/transfer/', views_lightning.treasury_transfer, name='treasury_transfer'),
    path('transactions/', views_lightning.transactions_list, name='transactions_list'),
    path('transactions/<int:pk>/delete/', views_lightning.treasury_txn_delete, name='treasury_txn_delete'),
    path('customers/', views_lightning.customers_receivables, name='customers_receivables'),
    path('customers/<int:pk>/', views_lightning.customer_detail, name='customer_detail'),
    path('customers/<int:pk>/collect/', views_lightning.customer_collect, name='customer_collect'),
    path('customers/<int:pk>/edit/', views_lightning.customer_edit, name='customer_edit'),
    path('customers/<int:pk>/payments/<int:ft_id>/void/', views_lightning.customer_payment_void, name='customer_payment_void'),
    path('parties/import/', views_lightning.party_import, name='party_import'),
    path('vendors/', views_lightning.vendors_payables, name='vendors_payables'),
    path('vendors/create/', views_lightning.vendor_create, name='vendor_create'),
    path('vendors/<int:pk>/', views_lightning.vendor_detail, name='vendor_detail'),
    path('vendors/<int:pk>/pay/', views_lightning.vendor_pay, name='vendor_pay'),
    path('vendors/<int:pk>/payments/<int:ft_id>/void/', views_lightning.vendor_payment_void, name='vendor_payment_void'),
    path('vendors/<int:pk>/fix-balance/', views_lightning.vendor_fix_balance, name='vendor_fix_balance'),
    path('vendors/<int:pk>/apply-credit/', views_lightning.vendor_apply_credit, name='vendor_apply_credit'),
    path('purchases/', views_lightning.purchase_list, name='purchase_list'),
    path('purchases/new/', views_lightning.purchase_create, name='purchase_create'),
    path('purchases/save/', views_lightning.purchase_save, name='purchase_save'),
    path('purchases/<int:pk>/edit/', views_lightning.purchase_edit, name='purchase_edit'),
    path('purchases/<int:pk>/delete/', views_lightning.purchase_delete, name='purchase_delete'),
    path('purchases/<int:pk>/return/', views_lightning.purchase_return, name='purchase_return'),
    path('purchases/<int:pk>/pay/', views_lightning.purchase_pay, name='purchase_pay'),
    path('purchases/<int:pk>/repair/', views_lightning.purchase_repair, name='purchase_repair'),
    path('purchases/<int:pk>/recost/', views_lightning.purchase_recost, name='purchase_recost'),
    # 📦 الشحنة المجمّعة — مصاريف مشتركة (شحن/جمارك/سفر) على كذا فاتورة شراء
    path('purchases/shipments/', views_lightning.shipment_list, name='shipment_list'),
    path('purchases/shipments/new/', views_lightning.shipment_form, name='shipment_create'),
    path('purchases/shipments/save/', views_lightning.shipment_save, name='shipment_save'),
    path('purchases/shipments/expenses/extract/', views_lightning.shipment_expenses_extract, name='shipment_expenses_extract'),
    path('purchases/shipments/<int:pk>/', views_lightning.shipment_form, name='shipment_edit'),
    path('purchases/shipments/<int:pk>/delete/', views_lightning.shipment_delete, name='shipment_delete'),
    # 🤖 استيراد فاتورة بالتصوير/Excel مع مراجعة قبل الحفظ
    path('purchases/export/', views_lightning.purchase_export, name='purchase_export'),
    path('purchases/import/', views_lightning.invoice_import, name='invoice_import'),
    path('purchases/import/template.xlsx', views_lightning.purchase_import_template, name='purchase_import_template'),
    path('purchases/import/extract/', views_lightning.invoice_import_extract, name='invoice_import_extract'),
    path('purchases/import/save/', views_lightning.invoice_import_save, name='invoice_import_save'),
    path('reports/', views_lightning.reports_hub, name='reports_hub'),
    path('reports/advisor/', views_lightning.business_advisor, name='business_advisor'),
    path('reports/advisor/ask/', views_lightning.business_advisor_ask, name='business_advisor_ask'),
    path('reports/sales/', views_lightning.sales_report, name='sales_report'),
    path('reports/customers/', views_lightning.customers_report, name='customers_report'),
    path('reports/customers/<int:pk>/', views_lightning.customer_statement, name='customer_statement'),
    path('reports/products/', views_lightning.products_report, name='products_report'),
    path('reports/reorder/', views_lightning.reorder_report, name='reorder_report'),
    path('reports/services/', views_lightning.services_report, name='services_report'),
    path('services/', views_lightning.services_catalog, name='services_catalog'),
    path('reports/invoice-sequence/', views_lightning.invoice_sequence_report, name='invoice_sequence_report'),
    path('reports/pnl/', views_lightning.pnl_report, name='pnl_report'),
    path('reports/trial-balance/', views_lightning.trial_balance, name='trial_balance'),
    path('reports/balance-sheet/', views_lightning.balance_sheet, name='balance_sheet'),
    # 🏛️ المحاسبة: إقفال الشهور بالترتيب + سداد ض.ق.م + دفتر أستاذ لكل حساب
    path('accounting/', views_lightning.accounting_center, name='accounting_center'),
    path('accounting/periods/', views_lightning.accounting_periods_action, name='accounting_periods_action'),
    path('accounting/vat/pay/', views_lightning.vat_payment, name='vat_payment'),
    path('accounting/ledger/<str:code>/', views_lightning.account_ledger, name='account_ledger'),
    path('invoices/', views_lightning.sale_invoice_list, name='sale_invoice_list'),
    path('invoices/<int:pk>/return/', views_lightning.sale_invoice_return, name='sale_invoice_return'),
    path('invoices/<int:pk>/deliver/', views_lightning.sale_invoice_deliver, name='sale_invoice_deliver'),
    path('reports/returns-audit/', views_lightning.returns_audit, name='returns_audit'),
    path('reports/returns-audit/<int:ret_id>/<int:line_id>/correct/', views_lightning.returns_audit_correct, name='returns_audit_correct'),
    # 📸 صور القطع المباعة (للمقارنة وقت المرتجع)
    path('invoices/<int:pk>/photos/', views_lightning.sale_invoice_photos, name='sale_invoice_photos'),
    path('invoices/<int:pk>/photos/upload/', views_lightning.sale_invoice_photos_upload, name='sale_invoice_photos_upload'),
    path('invoices/<int:pk>/photos/<int:photo_id>/delete/', views_lightning.sale_invoice_photo_delete, name='sale_invoice_photo_delete'),
    path('invoices/<int:pk>/edit/', views_lightning.sale_invoice_edit, name='sale_invoice_edit'),
    path('invoices/<int:pk>/pay/', views_lightning.sale_invoice_pay, name='sale_invoice_pay'),
    path('invoices/<int:pk>/name/', views_lightning.sale_invoice_set_name, name='sale_invoice_set_name'),
    path('invoices/<int:pk>/delete/', views_lightning.sale_invoice_delete, name='sale_invoice_delete'),
    path('products/', views_lightning.product_list, name='product_list'),
    # 🚚 تحويلات المخزون بين الفروع (خروج ← في الطريق ← استلام / إلغاء)
    path('purchase-orders/', views_purchase_orders.po_list, name='purchase_order_list'),  # 📝 أوامر الشراء
    path('purchase-orders/create/', views_purchase_orders.po_create, name='purchase_order_create'),
    path('purchase-orders/<int:pk>/', views_purchase_orders.po_detail, name='purchase_order_detail'),
    path('purchase-orders/<int:pk>/lines/', views_purchase_orders.po_lines, name='purchase_order_lines'),
    path('purchase-orders/<int:pk>/<str:action>/', views_purchase_orders.po_action, name='purchase_order_action'),
    path('eta/', views_eta.eta_overview, name='eta_overview'),  # 🧾 الفاتورة الإلكترونية
    path('invoices/<int:pk>/eta.json', views_eta.eta_invoice_json, name='eta_invoice_json'),
    path('serials/', views_serials.serials, name='serials'),  # 🔢 أرقام السيريال
    path('serials/register/', views_serials.serials_register, name='serials_register'),
    path('serials/<int:pk>/sell/', views_serials.serial_sell, name='serial_sell'),
    path('serials/<int:pk>/status/', views_serials.serial_status, name='serial_status'),
    path('stock-count/', views_stock_count.stock_count, name='stock_count'),  # 📋 الجرد الفعلي
    path('stock-transfers/', views_transfers.stock_transfer_list, name='stock_transfer_list'),
    path('stock-transfers/create/', views_transfers.stock_transfer_create, name='stock_transfer_create'),
    path('stock-transfers/<int:pk>/<str:action>/', views_transfers.stock_transfer_action, name='stock_transfer_action'),
    path('products/export/', views_lightning.product_export, name='product_export'),
    path('products/bulk-action/', views_lightning.product_bulk_action, name='product_bulk_action'),
    path('products/b2b-publish/', views_lightning.product_b2b_publish, name='product_b2b_publish'),
    path('products/fixit-sync/', views_lightning.fixit_sync_now, name='fixit_sync_now'),

    # 🎨 AI Image Studio — تغيير خلفية صور القطع بالذكاء الاصطناعي
    path('image-studio/', views.image_studio, name='image_studio'),
    path('image-studio/generate/', views.image_studio_generate, name='image_studio_generate'),
    path('image-studio/apply/', views.image_studio_apply, name='image_studio_apply'),
    path('image-studio/revert/', views.image_studio_revert, name='image_studio_revert'),

    # 👨‍🔧 واجهة كشك الفنيين (Tablet UI) لضبط وقت المهام والإنتاجية
    path('mechanic-bay/', views.mechanic_kiosk_interface, name='mechanic_kiosk'),

    # 🛠️ DMS Tier-1 — Tech Workspace (Pillar 3)
    path('tech-workspace/', views_tech.tech_workspace, name='tech_workspace'),

    # 🧑‍💼 DMS Tier-1 — HR Workspace (Pillar 1 — attendance review)
    path('hr-workspace/', views_hr.hr_workspace, name='hr_workspace'),
    path('switch-branch/', views_staff.switch_branch, name='switch_branch'),
    path('staff/', views_staff.staff_list, name='staff_list'),
    path('staff/add/', views_staff.add_employee, name='add_employee'),
    path('staff/<int:user_id>/edit/', views_staff.edit_employee, name='edit_employee'),

    # ▶️ RepairLog APIs (timer + flags + media)
    path('api/repair-log/start/',                       views_tech.repair_log_start,             name='repair_log_start'),
    path('api/repair-log/<int:log_id>/pause/',          views_tech.repair_log_pause,             name='repair_log_pause'),
    path('api/repair-log/<int:log_id>/resume/',         views_tech.repair_log_resume,            name='repair_log_resume'),
    path('api/repair-log/<int:log_id>/complete/',       views_tech.repair_log_complete,          name='repair_log_complete'),
    path('api/repair-log/<int:log_id>/flag-extra-parts/', views_tech.repair_log_flag_extra_parts, name='repair_log_flag_extra_parts'),
    path('api/repair-log/<int:log_id>/upload-media/',   views_tech.repair_log_upload_media,      name='repair_log_upload_media'),

    # 📍 GPS Attendance (Pillar 1)
    path('api/attendance/checkin/', views_tech.attendance_checkin_api, name='attendance_checkin'),

    # 🚗 Live OBD ingest (Pillar 2)
    path('api/obd/ingest/', ReceiveOBDDataView.as_view(), name='obd_ingest'),

    # =====================================================================
    # 🖨️ 2. محرك الطباعة، المشاركة، والتوثيق (Printing & Docs Engine)
    # =====================================================================
    path('invoice/<int:invoice_id>/print/a4/', views.print_invoice_a4, name='print_invoice_a4'),
    path('invoice/<int:invoice_id>/print/thermal/', views.print_invoice_thermal, name='print_invoice_thermal'),
    # 🤖 AI diagnostic findings — customer-facing printable report
    path('invoice/<int:invoice_id>/ai-diagnostics/', views.ai_diag_print, name='ai_diag_print'),
    # 🧮 Accountant / Sales review of the Unified Job Card
    path('invoice/<int:invoice_id>/review/', views.job_card_review, name='job_card_review'),
    # 🔧 DTC → Suggested Parts (live stock) — JSON APIs
    path('invoice/<int:invoice_id>/suggested-parts/', views.job_card_suggested_parts, name='job_card_suggested_parts'),
    path('invoice/<int:invoice_id>/suggested-parts/add/', views.job_card_suggested_part_add, name='job_card_suggested_part_add'),
    # 📩 Multi-supplier RFQ engine
    path('invoice/<int:invoice_id>/rfq/create/', views.rfq_create, name='rfq_create'),
    path('rfq/quote/<int:quote_id>/log/', views.rfq_log_quote, name='rfq_log_quote'),
    path('rfq/quote/<int:quote_id>/accept/', views.rfq_accept_quote, name='rfq_accept_quote'),
    path('rfq/<int:rfq_id>/cancel/', views.rfq_cancel, name='rfq_cancel'),  # 🗑️ إلغاء طلب تسعير
    # 🗼 RFQ Control Tower — inventory manager macro view
    path('inventory/rfq-management/', views.rfq_management, name='rfq_management'),
    # 🪪 Vehicle Health Passport — full lifetime timeline per VIN
    path('vehicle/<str:chassis_number>/passport/', views.vehicle_health_passport, name='vehicle_health_passport'),
    # Alias matching the CRM URL convention the customer requested
    path('crm/vehicle/<str:chassis_number>/', views.vehicle_health_passport, name='crm_vehicle_passport'),
    # 💚 Retention & Campaigns CRM dashboard + actions
    path('crm/retention/', views.retention_crm, name='retention_crm'),
    path('crm/nudge/<int:nudge_id>/whatsapp/', views.retention_send_whatsapp, name='retention_send_whatsapp'),
    path('crm/nudge/<int:nudge_id>/dismiss/', views.retention_dismiss, name='retention_dismiss'),
    path('crm/retention/refresh/', views.retention_refresh, name='retention_refresh'),
    # 🔎 CRM vehicle search (autocomplete)
    path('crm/search/', views.crm_vehicle_search, name='crm_vehicle_search'),
    # 🪪 Public Vehicle Health Passport via signed token
    path('passport/share/<str:token>/', views.vehicle_passport_share, name='vehicle_passport_share'),
    path('vehicle/<str:chassis_number>/passport/share-link/', views.vehicle_passport_share_link, name='vehicle_passport_share_link'),
    path('invoice/<int:invoice_id>/ai-diagnostics/pdf/', views.ai_diag_pdf, name='ai_diag_pdf'),
    # Public signed link — works without login (used for WhatsApp share)
    path('ai-diagnostics/share/<str:token>/', views.ai_diag_share, name='ai_diag_share'),
    path('invoice/<int:invoice_id>/export/pdf/', views.export_invoice_pdf, name='export_invoice_pdf'),
    
    # 🚀 مشاركة الفاتورة عبر WhatsApp API 
    path('invoice/<int:invoice_id>/share/whatsapp/', views.share_invoice_whatsapp, name='share_invoice_whatsapp'),

    # ✍️ حفظ التوقيع الإلكتروني للإقرار بالضمان (Legal Compliance)
    path('invoice/<int:invoice_id>/sign/', views.capture_digital_signature, name='capture_signature'),

    # =====================================================================
    # 🚗 3. جواز السفر الرقمي للمركبات (Vehicle Digital Twin)
    # =====================================================================
    # عرض الـ History للسيارة عبر الـ VIN لرفع قيمتها السوقية عند إعادة البيع
    path('vehicle/<str:chassis_number>/history/', views.vehicle_history, name='vehicle_history'),
    
    # 🚀 توليد QR Code للسيارة (مُكيش لمدة 24 ساعة لتسريع الطباعة)
    path('vehicle/<str:chassis_number>/qr/', cache_page(60 * 60 * 24)(views.generate_vehicle_qr), name='vehicle_qr'),

    # =====================================================================
    # 🌐 4. الربط الخارجي والتكامل الإقليمي (Webhooks & Regional Sync)
    # 🛡️ ابتكار: إعفاء الـ CSRF هنا إلزامي مع تطبيق Hmac Validation داخل الـ View
    # =====================================================================
    path('webhooks/fixit/order/', fixit_order_webhook, name='fixit_order_webhook'),

    # 🛡️ حارس المرتجعات — العميل يصوّر القطعة قبل/بعد الشرا ويعرف تنفع ترجع ولا لأ
    path('webhooks/fixit/return/verify/', fixit_return_verify_webhook, name='fixit_return_verify'),
    # واجهات المحل الداخلية (تسجيل دخول مطلوب)
    path('returns/fingerprint/<int:item_id>/', fingerprint_dispatch_view, name='return_fingerprint'),
    path('returns/verify/<int:guard_id>/', verify_return_view, name='return_verify'),

    # 🔩 الفك التدريجي + قوالب الفك (Reverse BOM)
    path('disassembly/', disassembly_views.workspace, name='disassembly_workspace'),
    path('disassembly/templates/', disassembly_views.list_templates, name='disassembly_templates'),
    path('disassembly/load-template/', disassembly_views.load_template, name='disassembly_load_template'),
    path('disassembly/result/<int:result_id>/update/', disassembly_views.update_result, name='disassembly_update_result'),
    path('disassembly/result/<int:result_id>/remove/', disassembly_views.remove_result, name='disassembly_remove_result'),
    path('disassembly/<int:event_id>/execute/', disassembly_views.execute_event, name='disassembly_execute'),
    path('webhooks/shopify/', csrf_exempt(views.shopify_webhook_receiver), name='shopify_webhook'),
    path('webhooks/payment/callback/', csrf_exempt(views.payment_gateway_callback), name='payment_callback'),
    
    # 📉 استقبال تنبيهات هبوط الأسعار من الرادار المركزي للـ B2B
    path('webhooks/mousstec/price-drop/', csrf_exempt(views.market_price_sync_webhook), name='market_price_sync'),
    
    # 💸 بوابة التكيف المالي لتحديث أسعار الصرف (Inflation Hedge)
    path('webhooks/regional/tax-forex-sync/', csrf_exempt(views.regional_tax_forex_sync_webhook), name='tax_forex_sync'),

    # =====================================================================
    # 🔗 5. واجهات البرمجة الموحدة (Enterprise RESTful API Gateway - v1)
    # =====================================================================
    
    # 📚 التوثيق الآلي للمطورين (مُكيش لتقليل تحميل السيرفر)
    path('api/v1/docs/', cache_page(60 * 60)(views.api_documentation_view), name='v1_api_docs'),

    path('api/v1/', include([
        
        # 🏎️ مسارات الفحص الذكية واستقبال إشارات הـ IoT (Automotive Telemetry OBD2)
        path('telemetry/diagnostic-report/', views.receive_diagnostic_report, name='v1_diagnostic_report_receiver'),
        
        # ⏱️ إدارة الورديات وإنتاجية الفنيين
        path('mechanic/shift/<str:action>/', views.tech_shift_manager_api, name='v1_tech_shift_manager'),

        # 🏢 بوابة عقود الأساطيل (B2B Fleet SLAs)
        path('fleet/contracts/<str:contract_code>/balance/', views.fleet_contract_balance_api, name='v1_fleet_contract_balance'),

        # 📦 محرك الجرد السريع بالموبايل أو مسدس الباركود
        path('barcode-lookup/', views.barcode_lookup_api, name='v1_barcode_lookup'),
        path('inventory/cycle-count/', views.mobile_cycle_count_api, name='v1_cycle_count'),
        
        # 🔄 محرك المطابقة الهندسية والبدائل (OEM Cross-Reference)
        path('inventory/parts-cross-match/', views.parts_cross_reference_api, name='v1_parts_cross_match'),


        # ⚡ مزامنة الـ POS عند عودة الإنترنت (Offline Resilience)
        path('inventory/offline-sync/', views.offline_pos_sync_api, name='v1_offline_pos_sync'),
        
        # 📊 التقارير غير المتزامنة لحماية الرامات من الانهيار
        path('reports/export/request/', views.request_async_report_api, name='v1_request_async_report'),
        path('reports/export/download/<str:task_id>/', views.download_async_report_api, name='v1_download_async_report'),

        # =================================================================
        # 👑 محركات السوق والمشتريات (B2B & Procurement)
        # =================================================================
        
        # 🛒 بحث حي في السوق المشترك
        path('b2b/market/search/', views.b2b_market_search_api, name='v1_b2b_market_search'),
        
        # ♻️ الاسترداد التلقائي لتأمين الكور
        path('core-charge/return/<int:item_id>/', views.return_core_charge_api, name='v1_return_core_charge'),
        
        # ⚖️ طلب مزاد عكسي لتوفير النواقص من السوق المركزي
        path('b2b/bidding/create/', views.create_blind_bid_api, name='v1_create_blind_bid'),
        
        # 🚢 حاسبة تقطيع السيارات الاستيراد وتوزيع التكلفة
        path('scrap/dismantle/<int:job_id>/', views.distribute_scrap_cost_api, name='v1_distribute_scrap_cost'),
        
        # =================================================================
        # 🧠 الطبقة الإدراكية للذكاء الاصطناعي (Cognitive AI Layer & MAS)
        # =================================================================

        # 🚀 🚀 الأوركسترا المجمعة (Multi-Agent Pipeline) - المسار المركزي الجديد
        path('ai/orchestrator/', views.unified_ai_agent_orchestrator_api, name='v1_ai_orchestrator'),

        # 🤖 وكيل التشخيص المستقل (DTC Prognostics)
        path('ai/estimate-repair/', views.ai_repair_estimator_api, name='v1_ai_repair_estimator'),

        # 👁️ وكيل الرؤية لفواتير الموردين (AI OCR Scanner)
        path('ai/scan-invoice/', views.ai_ocr_invoice_scanner_api, name='v1_ai_invoice_scanner'),
        
        # 🪪 وكيل مسح التراخيص והـ VIN (AI Vehicle ID Document)
        path('ai/scan-vehicle-docs/', views.ai_vehicle_docs_scanner_api, name='v1_ai_vehicle_docs_scanner'),

        # 🚀 وكيل الاستطلاع المبكر لتحليل أسعار المنافسين لايف
        path('ai/market-recon/', views.ai_competitor_recon_api, name='v1_ai_competitor_recon'),

        # =================================================================
        # 📊 التقارير المالية والأرباح والخسائر (P&L & Analytics)
        # =================================================================
        path('reports/profit-loss/', views.profit_loss_report_api, name='v1_profit_loss_report'),
        path('reports/inventory-forecast/', views.inventory_forecast_api, name='v1_inventory_forecast'),
        path('reports/product-profitability/', views.product_profitability_api, name='v1_product_profitability'),
        path('reports/inventory-movements/', views.inventory_movement_log_api, name='v1_inventory_movements'),
        path('reports/trial-balance/', views.trial_balance_api, name='v1_trial_balance'),
        path('reports/balance-sheet/', views.balance_sheet_api, name='v1_balance_sheet'),
        path('accounting/ledger/<int:account_id>/', views.account_ledger_api, name='v1_account_ledger'),

        # 🏛️ Full accrual accounting cycle — financial statements
        path('accounting/income-statement/', views.income_statement_api, name='v1_income_statement'),
        path('accounting/balance-sheet/', views.balance_sheet_v2_api, name='v1_balance_sheet_accrual'),
        path('accounting/trial-balance/', views.trial_balance_v2_api, name='v1_trial_balance_accrual'),
        path('accounting/cash-flow/', views.cash_flow_api, name='v1_cash_flow'),
        path('accounting/general-ledger/<str:code>/', views.general_ledger_api, name='v1_general_ledger'),
        path('accounting/aging/receivables/', views.receivables_aging_api, name='v1_ar_aging'),
        path('accounting/aging/payables/', views.payables_aging_api, name='v1_ap_aging'),
        path('accounting/journal/', views.journal_entries_api, name='v1_journal_entries'),

        # 🏦 Bank Reconciliation
        path('bank/upload/', views.bank_statement_upload, name='v1_bank_upload'),
        path('bank/<int:statement_id>/auto-match/', views.bank_reconciliation_auto_match, name='v1_bank_auto_match'),

        # =================================================================
        # 📥 الاستيراد الآمن (Safe Import System)
        # =================================================================
        path('import/upload/', views.import_upload_api, name='v1_import_upload'),
        path('import/<uuid:session_id>/preview/', views.import_preview_api, name='v1_import_preview'),
        path('import/<uuid:session_id>/confirm/', views.import_confirm_api, name='v1_import_confirm'),
        path('import/<uuid:session_id>/rollback/', views.import_rollback_api, name='v1_import_rollback'),

        # =================================================================
        # 📄 كشوف الحساب (Statement of Account)
        # =================================================================
        # 🚗 تصفية المركبات حسب العميل (Vehicle-Customer Filter)
        path('vehicles/by-customer/<int:customer_id>/', views.vehicles_by_customer_api, name='v1_vehicles_by_customer'),

        path('statement/customer/<int:customer_id>/', views.customer_statement_api, name='v1_customer_statement'),
        path('statement/vendor/<int:vendor_id>/', views.vendor_statement_api, name='v1_vendor_statement'),

    ])),

    # =====================================================================
    # 🖨️ كشوف الحساب للطباعة (Statement Print Views)
    # =====================================================================
    path('statement/customer/<int:customer_id>/print/', views.customer_statement_print, name='customer_statement_print'),
    path('statement/vendor/<int:vendor_id>/print/', views.vendor_statement_print, name='vendor_statement_print'),
]