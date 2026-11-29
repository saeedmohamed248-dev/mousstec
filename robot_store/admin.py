"""الإدارة الأساسية في /superadmin/robots/ — ده احتياطي في لوحة Django."""
from django.contrib import admin

from .models import RobotCapability, RobotFAQ, RobotImage, RobotOrder, RobotProduct, RobotStoreSettings


class RobotImageInline(admin.TabularInline):
    model = RobotImage
    extra = 1


@admin.register(RobotProduct)
class RobotProductAdmin(admin.ModelAdmin):
    list_display = ('name', 'form_factor', 'status', 'billing', 'price_egp', 'is_featured', 'is_active', 'sort_order')
    list_editable = ('status', 'is_featured', 'is_active', 'sort_order')
    list_filter = ('status', 'form_factor', 'is_active')
    search_fields = ('name', 'name_en', 'tagline')
    filter_horizontal = ('capabilities',)
    inlines = [RobotImageInline]


@admin.register(RobotOrder)
class RobotOrderAdmin(admin.ModelAdmin):
    list_display = ('created_at', 'kind', 'product', 'full_name', 'phone', 'company', 'quantity',
                    'amount_egp', 'paid_egp', 'status')
    list_filter = ('kind', 'status', 'product')
    search_fields = ('full_name', 'phone', 'email', 'company')
    readonly_fields = ('code', 'paymob_order_id', 'paid_at', 'paid_egp', 'created_at')


admin.site.register(RobotCapability)
admin.site.register(RobotFAQ)
admin.site.register(RobotStoreSettings)
