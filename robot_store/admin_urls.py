from django.urls import path

from . import admin_views as v
from . import brain_admin as b

urlpatterns = [
    path('', v.dashboard, name='robots_admin'),
    path('orders/<int:pk>/', v.order_update, name='robots_admin_order'),
    path('products/new/', v.product_edit, name='robots_admin_product_new'),
    path('products/<int:pk>/', v.product_edit, name='robots_admin_product'),
    path('products/<int:pk>/action/', v.product_action, name='robots_admin_product_action'),
    path('caps/', v.cap_save, name='robots_admin_caps'),
    path('faq/', v.faq_save, name='robots_admin_faq'),
    path('reviews/', v.review_save, name='robots_admin_reviews'),
    path('audiences/', v.audience_save, name='robots_admin_audiences'),
    path('settings/', v.settings_save, name='robots_admin_settings'),
    path('design/', v.design_save, name='robots_admin_design'),
    path('addons/', v.addon_save, name='robots_admin_addons'),
    path('designs/', v.rdesign_save, name='robots_admin_rdesigns'),
    path('subs/', v.entitlement_save, name='robots_admin_subs'),
    # 🧠 مخ موس المركزي: المخ لكل الروبوتات، كل شركة، الكونسول، والكلام من الروبوتات (brain_admin.py)
    path('brain/', b.brain, name='robots_admin_brain'),
    path('brain/save/', b.brain_save, name='robots_admin_brain_save'),
    path('brain/company/<int:pk>/', b.company_save, name='robots_admin_brain_company'),
    path('brain/console/', b.console, name='robots_admin_brain_console'),
    path('brain/speak/', b.speak, name='robots_admin_brain_speak'),
    path('brain/wifi/', b.wifi, name='robots_admin_brain_wifi'),       # 📶 واي فاي الروبوت من غير ما يتفتح
]
