from django.contrib import admin

from .models import ScheduledJobRun


@admin.register(ScheduledJobRun)
class ScheduledJobRunAdmin(admin.ModelAdmin):
    list_display = ("job_name", "run_period_key", "status", "ran_at")
    list_filter = ("job_name", "status")
