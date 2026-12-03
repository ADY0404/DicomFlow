from django.contrib import admin

from .models import DepositTransaction, Expense, OnlinePaymentAttempt, Payment


@admin.register(Payment)
class PaymentAdmin(admin.ModelAdmin):
    list_display = (
        "receipt_number",
        "tenancy",
        "amount",
        "method",
        "payment_date",
        "received_by",
        "is_voided",
    )
    list_filter = ("method", "is_voided", "payment_date", "tenancy__room__hostel")
    search_fields = ("receipt_number", "tenancy__full_name", "reference_no")


@admin.register(DepositTransaction)
class DepositTransactionAdmin(admin.ModelAdmin):
    list_display = ("tenancy", "tx_type", "amount", "method", "tx_date", "recorded_by")
    list_filter = ("tx_type", "method", "tx_date", "tenancy__room__hostel")
    search_fields = ("tenancy__full_name", "notes")


@admin.register(Expense)
class ExpenseAdmin(admin.ModelAdmin):
    list_display = ("hostel", "category", "vendor_name", "description", "amount", "payment_method", "expense_date", "recorded_by")
    list_filter = ("hostel", "category", "payment_method", "expense_date")
    search_fields = ("description", "vendor_name", "reference_no", "hostel__name")


@admin.register(OnlinePaymentAttempt)
class OnlinePaymentAttemptAdmin(admin.ModelAdmin):
    list_display = ("reference", "tenancy", "category", "amount", "provider", "status", "created_at")
    list_filter = ("category", "provider", "status")
    search_fields = ("reference", "payer_reference", "tenancy__full_name")
