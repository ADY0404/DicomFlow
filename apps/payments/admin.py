from django.contrib import admin

from .models import (
    ApprovalRequest,
    DailyCashUp,
    DepositTransaction,
    Expense,
    FinanceAuditLog,
    LateFeeCharge,
    OnlinePaymentAttempt,
    Payment,
    PaymentPlanInstallment,
    ReceiptSequence,
    UtilityBill,
)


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


@admin.register(FinanceAuditLog)
class FinanceAuditLogAdmin(admin.ModelAdmin):
    list_display = ("action", "actor", "hostel", "tenancy", "amount", "reference", "created_at")
    list_filter = ("action", "hostel", "created_at")
    search_fields = ("details", "reference", "actor__full_name")


@admin.register(ReceiptSequence)
class ReceiptSequenceAdmin(admin.ModelAdmin):
    list_display = ("year", "last_number")


@admin.register(ApprovalRequest)
class ApprovalRequestAdmin(admin.ModelAdmin):
    list_display = ("request_type", "amount", "status", "requested_by", "reviewed_by", "created_at")
    list_filter = ("request_type", "status")
    search_fields = ("reason", "requested_by__full_name")


@admin.register(DailyCashUp)
class DailyCashUpAdmin(admin.ModelAdmin):
    list_display = ("hostel", "cashup_date", "counted_cash", "counted_momo", "submitted_by", "verified_by")
    list_filter = ("hostel", "cashup_date")


@admin.register(UtilityBill)
class UtilityBillAdmin(admin.ModelAdmin):
    list_display = ("hostel", "utility_type", "billing_period", "amount", "status", "due_date")
    list_filter = ("hostel", "utility_type", "status")


@admin.register(PaymentPlanInstallment)
class PaymentPlanInstallmentAdmin(admin.ModelAdmin):
    list_display = ("tenancy", "label", "amount_due", "due_date", "status")
    list_filter = ("status", "due_date")
    search_fields = ("tenancy__full_name", "label")


@admin.register(LateFeeCharge)
class LateFeeChargeAdmin(admin.ModelAdmin):
    list_display = ("tenancy", "amount", "reason", "applied_by", "applied_at")
    search_fields = ("tenancy__full_name", "reason")
