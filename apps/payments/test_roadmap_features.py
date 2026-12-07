from datetime import date, timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.hostels.models import Hostel, Room
from apps.notifications.models import MessageDeliveryLog
from apps.payments.models import (
    ApprovalRequest,
    DailyCashUp,
    Expense,
    Payment,
    PaymentMethod,
    PaymentPlanInstallment,
    UtilityBill,
)
from apps.tenants.models import (
    RecurringMaintenanceJob,
    Tenancy,
    WaitlistEntry,
    detect_ghana_momo_network,
)

User = get_user_model()


class RoadmapFeaturesAndHealthTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_superuser(
            email="owner@road.test",
            username="roadowner",
            password="OwnerStrongPassword!99",
            full_name="Road Owner",
        )
        self.finance = User.objects.create_user(
            email="finance@road.test",
            username="roadfinance",
            password="StaffStrongPassword!99",
            full_name="Road Finance",
            role=User.Role.FINANCE_OFFICER,
        )
        self.caretaker = User.objects.create_user(
            email="caretaker@road.test",
            username="roadcaretaker",
            password="StaffStrongPassword!99",
            full_name="Road Caretaker",
            role=User.Role.CARETAKER,
        )
        self.tenant = User.objects.create_user(
            email="tenant@road.test",
            username="roadtenant",
            password="TenantStrongPassword!99",
            full_name="Road Tenant",
            role=User.Role.TENANT,
        )
        self.hostel = Hostel.objects.create(name="Horizon Hostel", has_multiple_floors=False)
        self.room = Room.objects.create(
            hostel=self.hostel, floor=None, room_number="H1", capacity=4, rent_per_person=Decimal("1000.00")
        )
        self.tenancy = Tenancy.objects.create(
            user=self.tenant,
            room=self.room,
            full_name="Kojo Antwi",
            phone_e164="+233241234567",
            email="tenant@road.test",
            guardian_contact="0201234567",
            id_type=Tenancy.IDType.GHANA_CARD,
            id_number="GHA-880000001-1",
            start_date=date(2026, 9, 1),
            end_date=timezone.localdate() + timedelta(days=90),
            amount_due=Decimal("1000.00"),
            is_confirmed=True,
        )

    def test_maker_checker_approval_blocks_self_approval_and_executes_void(self):
        payment = Payment.objects.create(
            tenancy=self.tenancy, amount=Decimal("300.00"), method=PaymentMethod.CASH, received_by=self.finance
        )
        self.client.force_login(self.finance)
        self.client.post(
            reverse("payments:create_approval"),
            {
                "request_type": ApprovalRequest.RequestType.VOID_PAYMENT,
                "payment_id": str(payment.pk),
                "amount": "300.00",
                "reason": "Entered wrong amount",
            },
        )
        req = ApprovalRequest.objects.get(payment=payment)
        # Maker cannot approve own request
        self.assertEqual(
            self.client.post(reverse("payments:review_approval", args=[req.pk]), {"decision": "approve"}).status_code,
            403,
        )

        # Second person (Owner) approves -> payment is voided
        self.client.force_login(self.owner)
        resp = self.client.post(reverse("payments:review_approval", args=[req.pk]), {"decision": "approve"})
        self.assertEqual(resp.status_code, 302)
        payment.refresh_from_db()
        self.assertTrue(payment.is_voided)
        req.refresh_from_db()
        self.assertEqual(req.status, ApprovalRequest.Status.APPROVED)

    def test_daily_cashup_variance_and_second_person_verification(self):
        today = timezone.localdate()
        Payment.objects.create(
            tenancy=self.tenancy, amount=Decimal("400.00"), method=PaymentMethod.CASH, payment_date=today, received_by=self.caretaker
        )
        self.client.force_login(self.caretaker)
        self.client.post(
            reverse("payments:cashup"),
            {
                "hostel": str(self.hostel.pk),
                "cashup_date": str(today),
                "counted_cash": "380.00",
                "counted_momo": "0.00",
                "handover_to": "Road Finance",
            },
        )
        cu = DailyCashUp.objects.get(hostel=self.hostel, cashup_date=today)
        self.assertEqual(cu.expected_cash, Decimal("400.00"))
        self.assertEqual(cu.cash_variance, Decimal("-20.00"))

        # Finance verifies handover
        self.client.force_login(self.finance)
        self.assertEqual(self.client.post(reverse("payments:verify_cashup", args=[cu.pk])).status_code, 302)
        cu.refresh_from_db()
        self.assertEqual(cu.verified_by_id, self.finance.pk)

    def test_utilities_billing_and_payment_plans_pre_due_reminders(self):
        self.client.force_login(self.finance)
        self.client.post(
            reverse("payments:utilities"),
            {
                "hostel": str(self.hostel.pk),
                "utility_type": UtilityBill.UtilityType.ELECTRICITY,
                "billing_period": "Dec 2026",
                "previous_reading": "100.00",
                "current_reading": "175.00",
                "amount": "220.00",
            },
        )
        bill = UtilityBill.objects.get(billing_period="Dec 2026")
        self.assertEqual(bill.units_used, Decimal("75.00"))
        self.client.post(reverse("payments:toggle_utility", args=[bill.pk]))
        bill.refresh_from_db()
        self.assertEqual(bill.status, UtilityBill.Status.PAID)
        self.assertTrue(Expense.objects.filter(hostel=self.hostel, amount=Decimal("220.00")).exists())

        # Payment plan instalment due in 3 days triggers pre-due reminder
        self.client.post(
            reverse("payments:payment_plans"),
            {
                "tenancy": str(self.tenancy.pk),
                "label": "Instalment 1",
                "due_date": str(timezone.localdate() + timedelta(days=3)),
                "amount_due": "500.00",
            },
        )
        self.assertEqual(PaymentPlanInstallment.objects.filter(tenancy=self.tenancy).count(), 1)
        call_command("run_weekly_maintenance", "--force")
        self.assertTrue(
            MessageDeliveryLog.objects.filter(subject__icontains="Upcoming Instalment Reminder").exists()
        )

    def test_momo_network_detection_waitlist_and_recurring_jobs(self):
        self.assertEqual(detect_ghana_momo_network("+233241234567"), "MTN")
        self.assertEqual(detect_ghana_momo_network("+233201234567"), "Telecel")
        self.assertEqual(detect_ghana_momo_network("+233271234567"), "AT")

        self.client.force_login(self.owner)
        self.client.post(
            reverse("tenants:waitlist"),
            {"hostel": str(self.hostel.pk), "full_name": "Ama Wait", "phone": "0241112222", "hold_fee": "100.00"},
        )
        self.assertTrue(WaitlistEntry.objects.filter(full_name="Ama Wait", hold_fee=Decimal("100.00")).exists())

        today = timezone.localdate()
        self.client.post(
            reverse("tenants:recurring_jobs"),
            {
                "hostel": str(self.hostel.pk),
                "title": "Water Tank Cleaning",
                "interval_days": "90",
                "next_due_date": str(today),
                "estimated_cost": "350.00",
            },
        )
        job = RecurringMaintenanceJob.objects.get(title="Water Tank Cleaning")
        self.client.post(reverse("tenants:complete_recurring_job", args=[job.pk]), {"log_expense": "on"})
        job.refresh_from_db()
        self.assertEqual(job.next_due_date, today + timedelta(days=90))
        self.assertTrue(Expense.objects.filter(description__icontains="Water Tank Cleaning").exists())

    def test_monthly_report_retention_my_data_setup_wizard_health_and_api(self):
        # Monthly owner report
        call_command("send_monthly_owner_report")
        self.assertTrue(MessageDeliveryLog.objects.filter(subject__icontains="Monthly Owner Report").exists())

        # Data retention command redacts old archived tenancy ID numbers
        old_archived = Tenancy.objects.create(
            room=self.room,
            full_name="Old Resident",
            phone_e164="+233240009999",
            email="old@road.test",
            guardian_contact="0200009999",
            id_type=Tenancy.IDType.GHANA_CARD,
            id_number="GHA-SECRET-OLD",
            amount_due=Decimal("1000.00"),
            status=Tenancy.Status.ARCHIVED,
            archived_at=timezone.now() - timedelta(days=400),
        )
        call_command("purge_archived_ids", "--days", "365")
        old_archived.refresh_from_db()
        self.assertEqual(old_archived.id_number, "REDACTED")

        # Tenant self-service JSON export
        self.client.force_login(self.tenant)
        my_data = self.client.get(reverse("tenants:my_data_export"))
        self.assertEqual(my_data.status_code, 200)
        self.assertEqual(my_data.json()["account"]["email"], "tenant@road.test")
        # Tenant blocked from staff REST API & Setup Wizard
        self.assertEqual(self.client.get(reverse("api_hostels")).status_code, 403)
        self.assertEqual(self.client.get(reverse("setup_wizard")).status_code, 403)

        # Public /health/ endpoint
        self.client.logout()
        health = self.client.get(reverse("health_check"))
        self.assertEqual(health.status_code, 200)
        self.assertEqual(health.json()["status"], "ok")

        # Owner Setup Wizard & REST API
        self.client.force_login(self.owner)
        wiz = self.client.get(reverse("setup_wizard"))
        self.assertEqual(wiz.status_code, 200)
        self.assertContains(wiz, "First-Run Setup Wizard")
        self.assertEqual(self.client.get(reverse("api_hostels")).status_code, 200)
        self.assertEqual(self.client.get(reverse("api_tenants")).status_code, 200)
        self.assertEqual(self.client.get(reverse("api_payments")).status_code, 200)
        self.assertEqual(self.client.get(reverse("api_summary")).status_code, 200)

        # Sign out other devices succeeds
        so = self.client.post(reverse("signout_other_devices"))
        self.assertEqual(so.status_code, 302)

    def test_list_views_have_bounded_query_count(self):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        for _ in range(10):
            Payment.objects.create(
                tenancy=self.tenancy,
                amount=Decimal("25.00"),
                method=PaymentMethod.MOMO,
                received_by=self.owner,
            )
        self.client.force_login(self.owner)
        with CaptureQueriesContext(connection) as ctx:
            resp = self.client.get(reverse("payments:list"))
        self.assertEqual(resp.status_code, 200)
        # Must stay well below N+1 threshold (10 payments should not add 10+ queries)
        self.assertLessEqual(len(ctx), 15)

    def test_csp_header_must_change_password_masked_id_and_self_hosted_vapid_gen(self):
        # Masked ID number hides middle characters
        self.assertEqual(self.tenancy.masked_id_number, "GHA-*********-1")

        # CSP header present on HTML responses
        self.client.force_login(self.owner)
        resp = self.client.get(reverse("dashboard"))
        self.assertIn("default-src 'self'", resp.get("Content-Security-Policy", ""))

        # must_change_password redirects to /account/change-password/ until updated
        self.finance.must_change_password = True
        self.finance.save(update_fields=["must_change_password"])
        self.client.force_login(self.finance)
        redir = self.client.get(reverse("dashboard"))
        self.assertEqual(redir.status_code, 302)
        self.assertEqual(redir["Location"], reverse("change_password"))

        upd = self.client.post(
            reverse("change_password"),
            {"new_password": "BrandNewStrongPass!99", "confirm_password": "BrandNewStrongPass!99"},
        )
        self.assertEqual(upd.status_code, 302)
        self.finance.refresh_from_db()
        self.assertFalse(self.finance.must_change_password)

        # Self-hosted VAPID key generator works offline with zero third-party services
        from io import StringIO
        out = StringIO()
        call_command("generate_vapid_keys", stdout=out)
        output = out.getvalue()
        self.assertIn("VAPID_PUBLIC_KEY=", output)
        self.assertIn("VAPID_PRIVATE_KEY=", output)
