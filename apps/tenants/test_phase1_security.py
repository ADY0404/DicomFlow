import hashlib
import hmac
import json
from datetime import date
from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse

from apps.hostels.models import Hostel, Room
from apps.payments.models import OnlinePaymentAttempt, Payment, PaymentMethod
from apps.tenants.models import MaintenanceRequest, RenewalDecision, RoomInspection, Tenancy

User = get_user_model()


class Phase1SecurityRegressionTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_superuser(
            email="owner@sec.test",
            password="OwnerPassword123!",
            full_name="Hostel Owner",
        )
        self.finance = User.objects.create_user(
            email="finance@sec.test",
            password="StaffPassword123!",
            full_name="Finance Officer",
            role=User.Role.FINANCE_OFFICER,
        )
        self.secretary = User.objects.create_user(
            email="secretary@sec.test",
            password="StaffPassword123!",
            full_name="Hostel Secretary",
            role=User.Role.SECRETARY,
        )
        self.supervisor = User.objects.create_user(
            email="supervisor@sec.test",
            password="StaffPassword123!",
            full_name="Hostel Supervisor",
            role=User.Role.SUPERVISOR,
        )
        self.tenant_user_1 = User.objects.create_user(
            email="tenant1@sec.test",
            password="TenantPassword123!",
            full_name="Tenant One",
            role=User.Role.TENANT,
        )
        self.tenant_user_2 = User.objects.create_user(
            email="tenant2@sec.test",
            password="TenantPassword123!",
            full_name="Tenant Two",
            role=User.Role.TENANT,
        )

        self.hostel = Hostel.objects.create(name="Security Hostel", has_multiple_floors=False)
        self.room = Room.objects.create(
            hostel=self.hostel,
            floor=None,
            room_number="S1",
            capacity=4,
            rent_per_person=Decimal("1000.00"),
        )
        self.tenancy_1 = Tenancy.objects.create(
            user=self.tenant_user_1,
            room=self.room,
            full_name="Tenant One",
            phone_e164="+233241111111",
            email="tenant1@sec.test",
            guardian_contact="0201111111",
            id_type=Tenancy.IDType.GHANA_CARD,
            id_number="GHA-111111111-1",
            start_date=date(2026, 9, 1),
            end_date=date(2027, 6, 30),
            amount_due=Decimal("1000.00"),
            is_confirmed=True,
        )
        self.tenancy_2 = Tenancy.objects.create(
            user=self.tenant_user_2,
            room=self.room,
            full_name="Tenant Two",
            phone_e164="+233242222222",
            email="tenant2@sec.test",
            guardian_contact="0202222222",
            id_type=Tenancy.IDType.GHANA_CARD,
            id_number="GHA-222222222-2",
            start_date=date(2026, 9, 1),
            end_date=date(2027, 6, 30),
            amount_due=Decimal("1000.00"),
            is_confirmed=True,
        )

    # C1: Tenants cannot self-credit via portal_pay_now_view
    def test_c1_tenant_cannot_self_credit_via_portal_pay_now(self):
        self.client.force_login(self.tenant_user_1)
        resp = self.client.post(
            reverse("payments:portal_pay_now", args=[self.tenancy_1.pk]),
            {
                "category": "RENT",
                "method": PaymentMethod.MOMO,
                "amount": "1000.00",
                "payer_reference": "FAKE-REF-123",
            },
        )
        self.assertEqual(resp.status_code, 302)
        self.assertIn("payment_submitted=1", resp["Location"])
        self.assertEqual(Payment.objects.filter(tenancy=self.tenancy_1).count(), 0)
        attempt = OnlinePaymentAttempt.objects.get(tenancy=self.tenancy_1, payer_reference="FAKE-REF-123")
        self.assertEqual(attempt.status, OnlinePaymentAttempt.Status.PENDING)
        self.assertEqual(attempt.provider, "PORTAL_SUBMISSION")

        fin = Tenancy.objects.with_financials().get(pk=self.tenancy_1.pk)
        self.assertEqual(fin.balance, Decimal("1000.00"))

    # C2: Payment list & monthly statement require can_manage_finance
    def test_c2_payment_list_and_statement_blocked_for_tenants_and_non_finance(self):
        Payment.objects.create(
            tenancy=self.tenancy_2,
            amount=Decimal("400.00"),
            method=PaymentMethod.MOMO,
            received_by=self.owner,
        )
        for user in (self.tenant_user_1, self.secretary, self.supervisor):
            self.client.force_login(user)
            self.assertEqual(self.client.get(reverse("payments:list")).status_code, 403)
            self.assertEqual(self.client.get(reverse("payments:monthly_statement")).status_code, 403)

        for user in (self.finance, self.owner):
            self.client.force_login(user)
            self.assertEqual(self.client.get(reverse("payments:list")).status_code, 200)
            self.assertEqual(self.client.get(reverse("payments:monthly_statement")).status_code, 200)

    # C3: Tenants cannot view maintenance queue or call staff write endpoints
    def test_c3_tenants_blocked_from_staff_maintenance_inspection_and_renewal_endpoints(self):
        ticket = MaintenanceRequest.objects.create(
            tenancy=self.tenancy_2,
            title="Broken AC",
            description="Not cooling",
        )
        decision = RenewalDecision.objects.create(
            tenancy=self.tenancy_2,
            decision=RenewalDecision.Decision.STAY,
            preferred_room=self.room,
        )

        self.client.force_login(self.tenant_user_1)
        self.assertEqual(self.client.get(reverse("tenants:maintenance_list")).status_code, 403)
        self.assertEqual(
            self.client.post(
                reverse("tenants:maintenance_update", args=[ticket.pk]),
                {"status": MaintenanceRequest.Status.RESOLVED},
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.post(
                reverse("tenants:inspection", args=[self.tenancy_2.pk]),
                {"inspection_type": "CHECK_OUT", "damage_charge": "999.00"},
            ).status_code,
            403,
        )
        self.assertEqual(RoomInspection.objects.filter(tenancy=self.tenancy_2).count(), 0)
        self.assertEqual(
            self.client.post(
                reverse("tenants:renew", args=[self.tenancy_2.pk]),
                {"start_date": "2027-07-01", "end_date": "2028-06-30"},
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.post(
                reverse("tenants:process_renewal", args=[decision.pk]),
                {"decision_action": "reject"},
            ).status_code,
            403,
        )
        self.assertEqual(self.client.get(reverse("hostels:rooms")).status_code, 403)
        self.assertEqual(self.client.get(reverse("hostels:announcements")).status_code, 403)

    # C4: Delegated can_manage_system user cannot escalate or touch Owner/Admin accounts
    def test_c4_delegated_system_admin_cannot_escalate_or_modify_owners(self):
        self.secretary.custom_permissions = {"can_manage_system": True}
        self.secretary.save(update_fields=["custom_permissions"])
        self.client.force_login(self.secretary)

        # Cannot reset Owner's password
        resp = self.client.post(
            reverse("hostels:reset_staff_password", args=[self.owner.pk]),
            {"new_password": "HackedPassword123!"},
        )
        self.assertEqual(resp.status_code, 403)
        self.owner.refresh_from_db()
        self.assertTrue(self.owner.check_password("OwnerPassword123!"))

        # Cannot create an ADMIN account
        resp = self.client.post(
            reverse("hostels:create_staff"),
            {
                "full_name": "Rogue Admin",
                "email": "rogue@sec.test",
                "password": "RoguePassword123!",
                "role": User.Role.ADMIN,
            },
        )
        self.assertEqual(resp.status_code, 403)
        self.assertFalse(User.objects.filter(email="rogue@sec.test").exists())

        # Cannot promote Supervisor to ADMIN
        resp = self.client.post(
            reverse("hostels:save_user_rbac", args=[self.supervisor.pk]),
            {"role": User.Role.ADMIN},
        )
        self.assertEqual(resp.status_code, 403)
        self.supervisor.refresh_from_db()
        self.assertEqual(self.supervisor.role, User.Role.SUPERVISOR)

        # Cannot deactivate Owner
        resp = self.client.post(reverse("hostels:toggle_staff", args=[self.owner.pk]))
        self.assertEqual(resp.status_code, 403)
        self.owner.refresh_from_db()
        self.assertTrue(self.owner.is_active)

        # Cannot grant can_manage_system to a role group
        resp = self.client.post(
            reverse("hostels:save_group_rbac"),
            {"role": User.Role.SUPERVISOR, "can_manage_system": "on"},
        )
        self.assertEqual(resp.status_code, 403)

    # C5: Paystack init requires login and ownership
    @override_settings(PAYSTACK_SECRET_KEY="sk_test_dummy")
    def test_c5_paystack_init_requires_login_and_ownership(self):
        # Anonymous user redirected to login, no attempt created
        resp = self.client.post(
            reverse("payments:paystack_init", args=[self.tenancy_1.pk]),
            {"amount": "500.00"},
        )
        self.assertEqual(resp.status_code, 302)
        self.assertIn("/staff/", resp["Location"])
        self.assertEqual(OnlinePaymentAttempt.objects.count(), 0)

        # Another tenant is forbidden
        self.client.force_login(self.tenant_user_2)
        resp = self.client.post(
            reverse("payments:paystack_init", args=[self.tenancy_1.pk]),
            {"amount": "500.00"},
        )
        self.assertEqual(resp.status_code, 403)
        self.assertEqual(OnlinePaymentAttempt.objects.count(), 0)

    # C6: Paystack webhook and callback verify amount, currency, and use system actor
    @override_settings(PAYSTACK_SECRET_KEY="sk_test_webhook_secret")
    def test_c6_paystack_webhook_verifies_amount_currency_and_uses_system_actor(self):
        attempt = OnlinePaymentAttempt.objects.create(
            tenancy=self.tenancy_1,
            category=OnlinePaymentAttempt.Category.RENT,
            method=PaymentMethod.MOMO,
            reference="HF-TEST-AMT1",
            amount=Decimal("500.00"),
            provider="PAYSTACK",
            status=OnlinePaymentAttempt.Status.PENDING,
        )

        def _post_webhook(payload_dict):
            body = json.dumps(payload_dict).encode("utf-8")
            sig = hmac.new(b"sk_test_webhook_secret", body, hashlib.sha512).hexdigest()
            return self.client.post(
                reverse("payments:paystack_webhook"),
                data=body,
                content_type="application/json",
                HTTP_X_PAYSTACK_SIGNATURE=sig,
            )

        # Wrong amount (100 pesewas instead of 50000) -> NOT credited
        resp = _post_webhook({
            "event": "charge.success",
            "data": {"reference": "HF-TEST-AMT1", "amount": 100, "currency": "GHS"},
        })
        self.assertEqual(resp.status_code, 200)
        attempt.refresh_from_db()
        self.assertEqual(attempt.status, OnlinePaymentAttempt.Status.PENDING)
        self.assertEqual(Payment.objects.filter(tenancy=self.tenancy_1).count(), 0)

        # Wrong currency (USD instead of GHS) -> NOT credited
        resp = _post_webhook({
            "event": "charge.success",
            "data": {"reference": "HF-TEST-AMT1", "amount": 50000, "currency": "USD"},
        })
        self.assertEqual(resp.status_code, 200)
        attempt.refresh_from_db()
        self.assertEqual(attempt.status, OnlinePaymentAttempt.Status.PENDING)

        # Exact amount + GHS -> credited to dedicated Paystack system actor (not self.owner)
        resp = _post_webhook({
            "event": "charge.success",
            "data": {"reference": "HF-TEST-AMT1", "amount": 50000, "currency": "GHS"},
        })
        self.assertEqual(resp.status_code, 200)
        attempt.refresh_from_db()
        self.assertEqual(attempt.status, OnlinePaymentAttempt.Status.SUCCESS)
        payment = Payment.objects.get(tenancy=self.tenancy_1)
        self.assertEqual(payment.amount, Decimal("500.00"))
        self.assertNotEqual(payment.received_by_id, self.owner.pk)
        self.assertEqual(payment.received_by.full_name, "Paystack Gateway")
        self.assertFalse(payment.received_by.is_active)

    @override_settings(PAYSTACK_SECRET_KEY="sk_test_cb_secret")
    @patch("apps.payments.paystack.requests.get")
    def test_c6_paystack_callback_rejects_amount_mismatch(self, mock_get):
        attempt = OnlinePaymentAttempt.objects.create(
            tenancy=self.tenancy_1,
            category=OnlinePaymentAttempt.Category.RENT,
            method=PaymentMethod.MOMO,
            reference="HF-TEST-CB1",
            amount=Decimal("500.00"),
            provider="PAYSTACK",
            status=OnlinePaymentAttempt.Status.PENDING,
        )
        mock_resp = MagicMock()
        mock_resp.ok = True
        mock_resp.json.return_value = {
            "status": True,
            "data": {"status": "success", "amount": 100, "currency": "GHS"},
        }
        mock_get.return_value = mock_resp

        resp = self.client.get(reverse("payments:paystack_callback"), {"reference": "HF-TEST-CB1"})
        self.assertEqual(resp.status_code, 302)
        attempt.refresh_from_db()
        self.assertEqual(attempt.status, OnlinePaymentAttempt.Status.PENDING)
        self.assertEqual(Payment.objects.filter(tenancy=self.tenancy_1).count(), 0)

    # I5: Open redirect validation on next parameter
    def test_i5_open_redirects_are_blocked(self):
        self.client.force_login(self.secretary)
        for bad_next in ("https://evil.example/phish", "//evil.example/phish"):
            resp = self.client.post(
                reverse("tenants:send_email_reminder", args=[self.tenancy_1.pk]),
                {"next": bad_next},
            )
            self.assertEqual(resp.status_code, 302)
            self.assertEqual(resp["Location"], reverse("tenants:detail", args=[self.tenancy_1.pk]))

            resp2 = self.client.post(
                reverse("tenants:reassign_secretary", args=[self.tenancy_1.pk]),
                {"note": "Check", "next": bad_next},
            )
            self.assertEqual(resp2.status_code, 302)
            self.assertEqual(resp2["Location"], reverse("tenants:detail", args=[self.tenancy_1.pk]))

        self.client.force_login(self.owner)
        resp3 = self.client.post(
            reverse("hostels:create_staff"),
            {"full_name": "", "email": "", "password": "short", "next": "//evil.example/phish"},
        )
        self.assertEqual(resp3.status_code, 302)
        self.assertEqual(resp3["Location"], reverse("hostels:settings"))
