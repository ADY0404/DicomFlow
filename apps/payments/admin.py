from django.contrib import admin

from .models import DepositTransaction, Expense, Payment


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
    list_display = ("hostel", "category", "description", "amount", "expense_date", "recorded_by")
    list_filter = ("hostel", "category", "expense_date")
    search_fields = ("description", "hostel__name")
