from django.urls import path

from . import automation, backups, controls, exports, payment_links, paystack, portfolio, reports, views

app_name = "payments"

urlpatterns = [
    path("payments/", views.payment_list_view, name="list"),
    path("payments/new/", views.record_payment_view, name="create"),
    path("payments/bulk/", views.bulk_record_payments_view, name="bulk_create"),
    path("payments/approvals/", controls.approvals_queue_view, name="approvals"),
    path("payments/approvals/create/", controls.create_approval_request_view, name="create_approval"),
    path("payments/approvals/<uuid:pk>/review/", controls.review_approval_view, name="review_approval"),
    path("payments/cash-up/", controls.daily_cashup_view, name="cashup"),
    path("payments/cash-up/<uuid:pk>/verify/", controls.verify_cashup_view, name="verify_cashup"),
    path("payments/utilities/", controls.utilities_view, name="utilities"),
    path("payments/utilities/<uuid:pk>/toggle/", controls.toggle_utility_paid_view, name="toggle_utility"),
    path("payments/plans/", controls.payment_plans_view, name="payment_plans"),
    path("payments/<uuid:pk>/receipt/", views.payment_receipt_view, name="receipt"),
    path("payments/<uuid:pk>/void/", views.void_payment_view, name="void"),
    path("payments/paystack/init/<uuid:tenancy_id>/", paystack.paystack_init_view, name="paystack_init"),
    path("payments/paystack/callback/", paystack.paystack_callback_view, name="paystack_callback"),
    path("payments/paystack/webhook/", paystack.paystack_webhook_view, name="paystack_webhook"),
    path("pay/<str:token>/", payment_links.payment_link_view, name="pay_link"),
    path("payments/link/<uuid:tenancy_id>/send/", payment_links.send_payment_link_view, name="send_pay_link"),
    path("backups/", backups.backups_view, name="backups"),
    path("reports/portfolio/", portfolio.portfolio_comparison_view, name="portfolio"),
    path("payments/late-fees/", automation.late_fees_view, name="late_fees"),
    path("payments/reconcile/", automation.statement_reconcile_view, name="reconcile"),
    path("expenses/vendors/", automation.vendor_statements_view, name="vendors"),
    path("reports/landlord-payouts/", automation.landlord_payouts_view, name="landlord_payouts"),
    path("payments/portal/pay/<uuid:tenancy_id>/", paystack.portal_pay_now_view, name="portal_pay_now"),
    path("payments/portal/receipt/<uuid:attempt_id>/", paystack.portal_receipt_view, name="portal_receipt"),
    path("payments/portal/submit/<uuid:tenancy_id>/", paystack.portal_submit_payment_view, name="portal_submit"),
    path("payments/portal/review/<uuid:attempt_id>/", paystack.review_portal_payment_view, name="portal_review"),
    path("expenses/", views.expense_list_view, name="expenses"),
    path("expenses/<uuid:pk>/delete/", views.delete_expense_view, name="delete_expense"),
    path("reports/monthly/", reports.monthly_statement_view, name="monthly_statement"),
    path("reports/analytics/", reports.analytics_report_view, name="analytics"),
    path("audit-log/", views.audit_log_view, name="audit_log"),
    path("exports/<str:kind>.<str:fmt>", exports.export_report_view, name="export"),
]
