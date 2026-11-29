from django.contrib import admin

from .models import RobotImage, RobotOrder, RobotProduct


class RobotImageInline(admin.TabularInline):
    model = RobotImage
    extra = 1


@admin.register(RobotProduct)
class RobotProductAdmin(admin.ModelAdmin):
    list_display = ('name', 'status', 'category', 'price_egp', 'deposit_egp', 'is_featured', 'is_active', 'sort_order')
    list_editable = ('status', 'is_featured', 'is_active', 'sort_order')
    list_filter = ('status', 'category', 'is_active', 'made_by_mousstec')
    search_fields = ('name', 'name_en', 'tagline')
    prepopulated_fields = {'slug': ('name_en',)}
    inlines = [RobotImageInline]


@admin.register(RobotOrder)
class RobotOrderAdmin(admin.ModelAdmin):
    list_display = ('created_at', 'kind', 'product', 'full_name', 'phone', 'company', 'quantity',
                    'amount_egp', 'paid_egp', 'status')
    list_filter = ('kind', 'status', 'product')
    list_editable = ('status',)
    search_fields = ('full_name', 'phone', 'email', 'company')
    readonly_fields = ('code', 'paymob_order_id', 'paid_at', 'paid_egp', 'created_at')
