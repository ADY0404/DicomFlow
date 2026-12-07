from django.urls import path

from apps.accounts.views import TenantLoginView
from . import inventory, leases, operations, views

app_name = "tenants"

urlpatterns = [
    path("register/", views.register_view, name="register"),
    path("register/htmx/hostel-fields/", views.register_hostel_fields, name="register_hostel_fields"),
    path("register/htmx/rooms/", views.register_rooms, name="register_rooms"),
    path("portal/login/", TenantLoginView.as_view(), name="portal_login"),
    path("portal/", views.tenant_portal_view, name="portal"),
    path("portal/my-data/", operations.tenant_my_data_export_view, name="my_data_export"),
    path("waitlist/", operations.waitlist_view, name="waitlist"),
    path("maintenance/recurring/", operations.recurring_jobs_view, name="recurring_jobs"),
    path("maintenance/recurring/<uuid:pk>/complete/", operations.complete_recurring_job_view, name="complete_recurring_job"),
    path("renewals/", views.renewals_queue_view, name="renewals"),
    path("renewals/<uuid:pk>/process/", views.process_renewal_decision_view, name="process_renewal"),
    path("maintenance/", views.maintenance_list_view, name="maintenance_list"),
    path("maintenance/<uuid:pk>/update/", views.maintenance_update_view, name="maintenance_update"),
    path("tenants/", views.tenant_list_view, name="list"),
    path("tenants/send-reminders/", views.send_bulk_debtor_reminders_view, name="send_bulk_reminders"),
    path("tenant-accounts/", views.tenant_accounts_view, name="accounts"),
    path("tenant-accounts/<uuid:pk>/update/", views.update_tenant_account_view, name="update_tenant_account"),
    path("tenant-accounts/<uuid:pk>/reset-password/", views.reset_tenant_password_view, name="reset_tenant_password"),
    path("tenant-accounts/<uuid:pk>/toggle/", views.toggle_tenant_account_view, name="toggle_tenant_account"),
    path("tenants/<uuid:pk>/", views.tenant_detail_view, name="detail"),
    path("tenants/<uuid:pk>/lease/", leases.lease_agreement_view, name="lease_agreement"),
    path("tenants/<uuid:pk>/inventory/", inventory.room_inventory_view, name="inventory"),
    path("tenants/<uuid:pk>/send-reminder/", views.send_email_reminder_view, name="send_email_reminder"),
    path("tenants/<uuid:pk>/reassign-secretary/", views.reassign_to_secretary_view, name="reassign_secretary"),
    path("secretary-tasks/<uuid:task_pk>/complete/", views.complete_secretary_task_view, name="complete_secretary_task"),
    path("tenants/<uuid:pk>/confirm/", views.confirm_registration_view, name="confirm_registration"),
    path("tenants/<uuid:pk>/settle-deposit/", views.settle_deposit_view, name="settle_deposit"),
    path("tenants/<uuid:pk>/bill-deposit/", views.bill_deposit_view, name="bill_deposit"),
    path("tenants/<uuid:pk>/override-rent/", views.override_rent_view, name="override_rent"),
    path("tenants/<uuid:pk>/set-lease/", views.set_lease_dates_view, name="set_lease"),
    path("tenants/<uuid:pk>/renew/", views.renew_tenancy_view, name="renew"),
    path("tenants/<uuid:pk>/transfer/", views.transfer_room_view, name="transfer"),
    path("tenants/<uuid:pk>/inspection/", views.log_inspection_view, name="inspection"),
    path("tenants/<uuid:pk>/inspection/<uuid:inspection_pk>/pay/", views.pay_inspection_charge_view, name="pay_inspection_charge"),
    path("tenants/<uuid:pk>/inspection/<uuid:inspection_pk>/void/", views.void_inspection_view, name="void_inspection"),
]
