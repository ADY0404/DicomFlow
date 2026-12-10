from datetime import date, timedelta
from decimal import Decimal
import zipfile
import io

from django.core import mail
from django.test import TestCase
from django.urls import reverse

from apps.accounts.models import User
from apps.hostels.models import Hostel, Room, SiteConfiguration
from apps.payments.models import DepositTransaction, Payment, PaymentMethod
from apps.payments.payment_links import make_payment_link_token
from apps.tenants.checkin import make_checkin_token
from apps.tenants.models import BackupSnapshot, IssuedAsset, RenewalDecision, RoomSwapRequest, Tenancy


class ModularFeatureSuiteAndToggleTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user(
            email="owner@test.com",
            username="owner_suite",
            password="Password123!",
            full_name="Owner User",
            role=User.Role.OWNER,
        )
        self.tenant_user = User.objects.create_user(
            email="resident@test.com",
            username="res_suite",
            password="Password123!",
            full_name="Ama Mensah",
            role=User.Role.TENANT,
        )
        self.hostel = Hostel.objects.create(
            name="Main Block", slug="main-block", has_multiple_floors=False, enable_deposits=True
        )
        self.room1 = Room.objects.create(
            hostel=self.hostel, room_number="101", capacity=2, rent_per_person=Decimal("2000.00")
        )
        self.room2 = Room.objects.create(
            hostel=self.hostel, room_number="102", capacity=2, rent_per_person=Decimal("2500.00")
        )
        self.tenancy = Tenancy.objects.create(
            user=self.tenant_user,
            room=self.room1,
            full_name="Ama Mensah",
            phone_e164="+233241112222",
            email="resident@test.com",
            guardian_contact="0249998888",
            id_number="GHA-123456",
            amount_due=Decimal("2000.00"),
            deposit_due=Decimal("500.00"),
            start_date=date.today() - timedelta(days=30),
            end_date=date.today() + timedelta(days=200),
            is_confirmed=True,
            academic_year="2025/2026",
        )
        DepositTransaction.objects.create(
            tenancy=self.tenancy,
            tx_type=DepositTransaction.TxType.COLLECTED,
            amount=Decimal("500.00"),
            method=PaymentMethod.MOMO,
            recorded_by=self.owner,
        )

    def test_all_11_features_and_master_toggles(self):
        self.client.force_login(self.owner)

        # 1. One-Tap Payment Link page & email dispatch
        token = make_payment_link_token(self.tenancy.pk)
        resp = self.client.get(reverse("payments:pay_link", kwargs={"token": token}))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Ama Mensah")
        resp = self.client.post(
            reverse("payments:send_pay_link", kwargs={"tenancy_id": self.tenancy.pk}),
            {"channel": "email"},
        )
        self.assertEqual(resp.status_code, 302)
        self.assertTrue(any("One-Tap Payment Link" in m.subject for m in mail.outbox))

        # 2. PDF Receipt Attachment on rent payment
        mail.outbox.clear()
        with self.captureOnCommitCallbacks(execute=True):
            resp = self.client.post(
                reverse("payments:create"),
                {
                    "tenancy": str(self.tenancy.pk),
                    "category": "RENT",
                    "amount": "1500.00",
                    "method": "MOMO",
                    "payment_date": str(date.today()),
                },
            )
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(Payment.objects.count(), 1)
        receipt_emails = [m for m in mail.outbox if "Payment Receipt" in m.subject]
        self.assertTrue(receipt_emails)
        self.assertTrue(receipt_emails[0].attachments)
        self.assertEqual(receipt_emails[0].attachments[0][2], "application/pdf")

        # 3. Floor Plan & Instant Bed Assignment
        resp = self.client.get(reverse("hostels:floor_plan"))
        self.assertEqual(resp.status_code, 200)
        resp = self.client.post(
            reverse("hostels:floor_plan_transfer"),
            {
                "tenancy_id": str(self.tenancy.pk),
                "target_room_id": str(self.room1.pk),
                "bed_label": "Bed A",
            },
        )
        self.assertEqual(resp.status_code, 302)
        self.tenancy.refresh_from_db()
        self.assertEqual(self.tenancy.bed_label, "Bed A")

        # 4. Digital Check-In QR Verification
        qr_token = make_checkin_token(self.tenancy.pk)
        resp = self.client.get(reverse("tenants:checkin_verify", kwargs={"token": qr_token}))
        self.assertEqual(resp.status_code, 200)
        resp = self.client.post(
            reverse("tenants:checkin_verify", kwargs={"token": qr_token}),
            {"action": "checkin", "key_label": "Key #101-A"},
        )
        self.assertEqual(resp.status_code, 302)
        self.tenancy.refresh_from_db()
        self.assertIsNotNone(self.tenancy.checked_in_at)
        self.assertEqual(IssuedAsset.objects.filter(tenancy=self.tenancy, label="Key #101-A").count(), 1)

        # 5. Keys & Asset Tracking + Return
        asset = IssuedAsset.objects.get(tenancy=self.tenancy, label="Key #101-A")
        resp = self.client.get(reverse("tenants:assets"))
        self.assertEqual(resp.status_code, 200)
        resp = self.client.post(
            reverse("tenants:return_asset", kwargs={"pk": asset.pk}),
            {"return_condition": "GOOD"},
        )
        self.assertEqual(resp.status_code, 302)
        asset.refresh_from_db()
        self.assertTrue(asset.is_returned)

        # 6. Tenant Room-Swap Request & Management Approval with Rent Difference
        self.client.force_login(self.tenant_user)
        resp = self.client.post(
            reverse("tenants:request_swap"),
            {"target_room": str(self.room2.pk), "reason": "Prefer quiet room"},
        )
        self.assertEqual(resp.status_code, 302)
        swap = RoomSwapRequest.objects.get(tenancy=self.tenancy)
        self.assertEqual(swap.rent_difference, Decimal("500.00"))

        self.client.force_login(self.owner)
        resp = self.client.post(
            reverse("tenants:review_swap", kwargs={"pk": swap.pk}),
            {"decision": "approve"},
        )
        self.assertEqual(resp.status_code, 302)
        self.tenancy.refresh_from_db()
        self.assertEqual(self.tenancy.room_id, self.room2.pk)
        self.assertEqual(self.tenancy.amount_due, Decimal("2500.00"))

        # 7. Move-Out Deposit Settlement & Clearance PDF
        resp = self.client.get(reverse("tenants:settlement", kwargs={"pk": self.tenancy.pk}) + "?format=pdf")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp["Content-Type"], "application/pdf")
        self.assertTrue(resp.content.startswith(b"%PDF-1.4"))

        # 8. Multi-Branch Portfolio Comparison
        resp = self.client.get(reverse("payments:portfolio"))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Main Block")

        # 9. Automated Backups ZIP Download
        resp = self.client.post(reverse("payments:backups"), {"action": "download"})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp["Content-Type"], "application/zip")
        zf = zipfile.ZipFile(io.BytesIO(resp.content))
        self.assertIn("tenancies.csv", zf.namelist())
        self.assertIn("payments.csv", zf.namelist())
        self.assertEqual(BackupSnapshot.objects.count(), 1)

        # 10. Academic Year Rollover Wizard
        RenewalDecision.objects.create(
            tenancy=self.tenancy,
            decision=RenewalDecision.Decision.STAY,
            preferred_room=self.room2,
        )
        resp = self.client.post(
            reverse("tenants:rollover"),
            {
                "next_academic_year": "2026/2027",
                "new_start_date": "2026-09-01",
                "new_end_date": "2027-06-30",
            },
        )
        self.assertEqual(resp.status_code, 302)
        self.assertTrue(Tenancy.objects.filter(academic_year="2026/2027", status=Tenancy.Status.ACTIVE).exists())

        # 11. Master Feature Toggles in Hostel Settings (turn OFF floor plan & portfolio)
        resp = self.client.post(
            reverse("hostels:save_feature_toggles"),
            {
                "current_academic_year": "2026/2027",
                "enable_public_registration": "on",
                # leave enable_floor_plan and enable_portfolio_comparison unchecked -> OFF
            },
        )
        self.assertEqual(resp.status_code, 302)
        cfg = SiteConfiguration.get_solo()
        self.assertFalse(cfg.enable_floor_plan)
        self.assertFalse(cfg.enable_portfolio_comparison)
        # Accessing disabled module redirects cleanly instead of rendering
        self.assertEqual(self.client.get(reverse("hostels:floor_plan")).status_code, 302)
        self.assertEqual(self.client.get(reverse("payments:portfolio")).status_code, 302)
