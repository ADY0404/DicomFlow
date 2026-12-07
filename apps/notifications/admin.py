from django.contrib import admin

from .models import (
    ActivityLog,
    DirectMessage,
    EmailMessage,
    MessageDeliveryLog,
    PushSubscription,
    ScheduledJobRun,
    SystemEvent,
)


@admin.register(ScheduledJobRun)
class ScheduledJobRunAdmin(admin.ModelAdmin):
    list_display = ("job_name", "run_period_key", "status", "ran_at")
    list_filter = ("job_name", "status")


@admin.register(EmailMessage)
class EmailMessageAdmin(admin.ModelAdmin):
    list_display = ("subject", "sender", "recipient_type", "status", "sent_at", "updated_at")
    list_filter = ("status", "recipient_type")
    search_fields = ("subject", "recipient_emails", "body")


@admin.register(ActivityLog)
class ActivityLogAdmin(admin.ModelAdmin):
    list_display = ("user", "category", "action", "created_at")
    list_filter = ("category", "created_at")
    search_fields = ("user__full_name", "action", "details")


@admin.register(DirectMessage)
class DirectMessageAdmin(admin.ModelAdmin):
    list_display = ("sender", "recipient", "is_read", "created_at")
    list_filter = ("is_read", "created_at")
    search_fields = ("sender__full_name", "recipient__full_name", "body")


@admin.register(PushSubscription)
class PushSubscriptionAdmin(admin.ModelAdmin):
    list_display = ("user", "is_active", "last_used_at", "created_at")
    list_filter = ("is_active",)
    search_fields = ("user__full_name", "endpoint")


@admin.register(SystemEvent)
class SystemEventAdmin(admin.ModelAdmin):
    list_display = ("event_type", "audience", "title", "hostel", "actor", "created_at")
    list_filter = ("event_type", "audience", "hostel")
    search_fields = ("title",)


@admin.register(MessageDeliveryLog)
class MessageDeliveryLogAdmin(admin.ModelAdmin):
    list_display = ("channel", "recipient", "status", "subject", "created_at")
    list_filter = ("channel", "status")
    search_fields = ("recipient", "subject", "error_detail")
