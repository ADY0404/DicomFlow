from django.urls import path

from . import exports, paystack, reports, views

app_name = "payments"

urlpatterns = [
    path("payments/", views.payment_list_view, name="list"),
    path("payments/new/", views.record_payment_view, name="create"),
    path("payments/bulk/", views.bulk_record_payments_view, name="bulk_create"),
    path("payments/<uuid:pk>/receipt/", views.payment_receipt_view, name="receipt"),
    path("payments/<uuid:pk>/void/", views.void_payment_view, name="void"),
    path("payments/paystack/init/<uuid:tenancy_id>/", paystack.paystack_init_view, name="paystack_init"),
    path("payments/paystack/callback/", paystack.paystack_callback_view, name="paystack_callback"),
    path("payments/paystack/webhook/", paystack.paystack_webhook_view, name="paystack_webhook"),
    path("payments/portal/pay/<uuid:tenancy_id>/", paystack.portal_pay_now_view, name="portal_pay_now"),
    path("payments/portal/receipt/<uuid:attempt_id>/", paystack.portal_receipt_view, name="portal_receipt"),
    path("payments/portal/submit/<uuid:tenancy_id>/", paystack.portal_submit_payment_view, name="portal_submit"),
    path("payments/portal/review/<uuid:attempt_id>/", paystack.review_portal_payment_view, name="portal_review"),
    path("expenses/", views.expense_list_view, name="expenses"),
    path("expenses/<uuid:pk>/delete/", views.delete_expense_view, name="delete_expense"),
    path("reports/monthly/", reports.monthly_statement_view, name="monthly_statement"),
    path("reports/analytics/", reports.analytics_report_view, name="analytics"),
    path("exports/<str:kind>.<str:fmt>", exports.export_report_view, name="export"),
]
