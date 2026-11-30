"""robot/admin.py — dashboards for devices, scans, access and procurement signals."""

from django.contrib import admin

from .models import (
    MotorCommandLog, ProcurementSignal, RobotAccessLog, RobotAlert, RobotFaceEnrollment,
    RobotCommand, RobotCustomerFace, RobotDevice, RobotEntry, RobotHeard, RobotHeardFix, RobotPageCall, RobotUnderstanding, RobotVoice,
    RobotReply, RobotScanEvent,
    RobotSnapshot, RobotSyncEvent, RobotTeacherUsage, RobotVoiceInteraction,
)


@admin.register(RobotCommand)
class RobotCommandAdmin(admin.ModelAdmin):
    list_display = ("created_at", "device", "kind", "status", "issued_by")
    list_filter = ("kind", "status", "device")
    readonly_fields = ("created_at", "sent_at", "done_at")


@admin.register(RobotSnapshot)
class RobotSnapshotAdmin(admin.ModelAdmin):
    list_display = ("created_at", "device", "reason", "requested_by")
    list_filter = ("reason", "device")
    readonly_fields = ("created_at",)


@admin.register(RobotAlert)
class RobotAlertAdmin(admin.ModelAdmin):
    list_display = ("created_at", "device", "kind", "message", "is_read")
    list_filter = ("kind", "is_read", "device")
    readonly_fields = ("created_at",)


@admin.register(RobotPageCall)
class RobotPageCallAdmin(admin.ModelAdmin):
    list_display = ("created_at", "device", "target_employee", "status", "created_by")
    list_filter = ("status", "device")
    readonly_fields = ("created_at", "announced_at")


@admin.register(RobotEntry)
class RobotEntryAdmin(admin.ModelAdmin):
    list_display = ("created_at", "device", "kind", "summary", "branch", "status")
    list_filter = ("kind", "status", "branch", "device")
    readonly_fields = ("created_at", "completed_at", "sale_invoice", "purchase_invoice",
                       "transaction")


@admin.register(RobotSyncEvent)
class RobotSyncEventAdmin(admin.ModelAdmin):
    list_display = ("created_at", "device", "kind", "client_uid", "applied")
    list_filter = ("kind", "applied", "device")
    readonly_fields = ("created_at",)


@admin.register(RobotCustomerFace)
class RobotCustomerFaceAdmin(admin.ModelAdmin):
    list_display = ("customer", "visit_count", "last_seen_at", "first_seen_at")
    search_fields = ("customer__name", "customer__phone")
    readonly_fields = ("first_seen_at", "last_seen_at")


@admin.register(RobotDevice)
class RobotDeviceAdmin(admin.ModelAdmin):
    list_display = ("name", "branch", "is_online", "firmware_version", "last_seen_at", "is_active")
    list_filter = ("branch", "is_active")
    search_fields = ("name", "device_uid")
    readonly_fields = ("api_token", "last_seen_at", "last_ip", "created_at")

    def save_model(self, request, obj, form, change):
        """A device added here gets a token minted, shown to the admin once."""
        from django.contrib import messages
        token = None
        if not obj.api_token:
            token = obj.issue_token()
        super().save_model(request, obj, form, change)
        if token:
            messages.warning(
                request,
                f"🔑 توكن الروبوت (انسخه في ROBOT_TOKEN بالفيرموير — مش هيتعرض تاني): {token}",
            )


@admin.register(RobotScanEvent)
class RobotScanEventAdmin(admin.ModelAdmin):
    list_display = ("created_at", "device", "purpose", "recognized_label",
                    "confidence", "product", "suggested_price", "sale_invoice")
    list_filter = ("purpose", "device")
    search_fields = ("recognized_label", "recognized_part_number")
    readonly_fields = ("created_at",)


@admin.register(RobotVoiceInteraction)
class RobotVoiceInteractionAdmin(admin.ModelAdmin):
    list_display = ("created_at", "device", "intent", "transcript", "employee")
    list_filter = ("intent", "device")
    search_fields = ("transcript", "reply_text")
    readonly_fields = ("created_at",)


@admin.register(RobotAccessLog)
class RobotAccessLogAdmin(admin.ModelAdmin):
    list_display = ("created_at", "device", "employee", "result", "action", "match_score")
    list_filter = ("result", "action", "device")
    readonly_fields = ("created_at",)


@admin.register(ProcurementSignal)
class ProcurementSignalAdmin(admin.ModelAdmin):
    list_display = ("created_at", "product", "branch", "quantity_on_hand",
                    "min_stock_level", "suggested_reorder_qty", "status")
    list_filter = ("status", "branch")
    search_fields = ("product__name", "product__part_number")
    readonly_fields = ("created_at", "resolved_at")


@admin.register(MotorCommandLog)
class MotorCommandLogAdmin(admin.ModelAdmin):
    list_display = ("created_at", "device", "actuator", "direction",
                    "duration_ms", "acknowledged")
    list_filter = ("actuator", "acknowledged", "device")
    readonly_fields = ("created_at", "acknowledged_at")


@admin.register(RobotFaceEnrollment)
class RobotFaceEnrollmentAdmin(admin.ModelAdmin):
    list_display = ("created_at", "device", "status", "created_by", "finished_at")
    list_filter = ("status", "device")
    readonly_fields = ("created_at", "finished_at", "entries")


@admin.register(RobotReply)
class RobotReplyAdmin(admin.ModelAdmin):
    list_display = ("topic", "answer", "branch", "is_active", "hit_count", "updated_at")
    list_filter = ("topic", "is_active", "branch")
    search_fields = ("questions", "answer")
    readonly_fields = ("hit_count", "created_at", "updated_at", "updated_by")


@admin.register(RobotHeard)
class RobotHeardAdmin(admin.ModelAdmin):
    list_display = ("created_at", "device", "local_text", "teacher", "teacher_text", "billed_seconds")
    list_filter = ("teacher", "device")
    search_fields = ("local_text", "teacher_text")
    readonly_fields = ("created_at",)


@admin.register(RobotTeacherUsage)
class RobotTeacherUsageAdmin(admin.ModelAdmin):
    list_display = ("created_at", "device", "teacher", "kind", "seconds", "billed_seconds")
    list_filter = ("teacher", "kind", "device")
    readonly_fields = ("created_at",)


@admin.register(RobotHeardFix)
class RobotHeardFixAdmin(admin.ModelAdmin):
    list_display = ("heard", "means", "seen", "is_active", "updated_at")
    list_filter = ("is_active",)
    search_fields = ("heard", "means")


@admin.register(RobotUnderstanding)
class RobotUnderstandingAdmin(admin.ModelAdmin):
    list_display = ("created_at", "device", "heard", "intent", "command", "source", "ms")
    list_filter = ("intent", "source", "device")
    search_fields = ("heard", "teacher_text", "command")
    readonly_fields = ("created_at",)


@admin.register(RobotVoice)
class RobotVoiceAdmin(admin.ModelAdmin):
    """«🔊 بنك صوت Gemini»: what's said in Gemini's voice without asking it again (robot/voices.py)."""
    list_display = ("text", "uses", "last_used", "created_at")
    search_fields = ("text",)
    exclude = ("pcm",)
    readonly_fields = ("key", "text", "rate", "uses", "last_used", "created_at")
