"""🔌 وصلة Claude في لوحة الأدمن: سجل كل نداء (قراءة بس) + إلغاء أي وصلة بضغطة."""
from django.contrib import admin

from .models import AccessToken, AuditLog, CustomerNote, InboxThread, OAuthClient


@admin.register(AuditLog)
class AuditLogAdmin(admin.ModelAdmin):
    list_display = ('created_at', 'action', 'is_write', 'ok', 'user', 'summary', 'ip_address')
    list_filter = ('is_write', 'ok', 'action')
    search_fields = ('action', 'summary')
    readonly_fields = [f.name for f in AuditLog._meta.fields]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.action(description='⛔ إلغاء الوصلة (Claude هيحتاج يسجّل دخول تاني)')
def revoke_tokens(modeladmin, request, queryset):
    queryset.update(revoked=True)


@admin.register(AccessToken)
class AccessTokenAdmin(admin.ModelAdmin):
    list_display = ('created_at', 'user', 'client', 'revoked', 'access_expires_at', 'last_used_at')
    list_filter = ('revoked',)
    actions = [revoke_tokens]
    readonly_fields = ('access_hash', 'refresh_hash', 'client', 'user', 'scope', 'access_expires_at',
                       'refresh_expires_at', 'created_at', 'last_used_at')

    def has_add_permission(self, request):
        return False


@admin.register(OAuthClient)
class OAuthClientAdmin(admin.ModelAdmin):
    list_display = ('client_name', 'client_id', 'created_at', 'created_ip')
    readonly_fields = ('client_id', 'client_secret_hash', 'created_at', 'created_ip')

    def has_add_permission(self, request):
        return False


@admin.register(CustomerNote)
class CustomerNoteAdmin(admin.ModelAdmin):
    list_display = ('created_at', 'tenant', 'author', 'note')
    search_fields = ('note', 'tenant__name')


@admin.register(InboxThread)
class InboxThreadAdmin(admin.ModelAdmin):
    list_display = ('subject', 'status', 'created_by_name', 'updated_at')
    list_filter = ('status',)
    search_fields = ('subject',)
