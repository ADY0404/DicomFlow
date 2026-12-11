from datetime import date, timedelta
from decimal import Decimal
import zipfile
import io

from django.core import mail
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse

from apps.accounts.models import User
from apps.hostels.models import Hostel, Room, SiteConfiguration
from apps.payments.models import DepositTransaction, Expense, LateFeeCharge, Payment, PaymentMethod
from apps.payments.payment_links import make_payment_link_token
from apps.tenants.checkin import make_checkin_token
from apps.tenants.models import (
    BackupSnapshot,
    BedReservation,
    IncidentLog,
    IssuedAsset,
    MaintenanceRequest,
    ParcelDelivery,
    PollResponse,
    RenewalDecision,
    ResidentPoll,
    RoomSwapRequest,
    Tenancy,
    VisitorLog,
)


class ModularFeatureSuiteAndToggleTests(TestCase):
    def setUp(self):
        cache.clear()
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

    def tearDown(self):
        cache.clear()
        super().tearDown()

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

    def test_next_level_10_modules_and_master_toggles(self):
        self.client.force_login(self.owner)

        # 1. Gate Visitor Check-In / Check-Out Log
        resp = self.client.get(reverse("tenants:visitors"))
        self.assertEqual(resp.status_code, 200)
        resp = self.client.post(
            reverse("tenants:visitors"),
            {
                "tenancy": str(self.tenancy.pk),
                "visitor_name": "Kofi Boateng",
                "visitor_phone": "0241234567",
                "id_number": "GHA-777888",
                "purpose": "Family visit",
            },
        )
        self.assertEqual(resp.status_code, 302)
        visitor = VisitorLog.objects.get(visitor_name="Kofi Boateng")
        self.assertIsNone(visitor.checked_out_at)
        resp = self.client.post(reverse("tenants:visitor_checkout", kwargs={"pk": visitor.pk}))
        self.assertEqual(resp.status_code, 302)
        visitor.refresh_from_db()
        self.assertIsNotNone(visitor.checked_out_at)

        # 2. Parcel & Delivery Desk + Pickup
        resp = self.client.get(reverse("tenants:parcels"))
        self.assertEqual(resp.status_code, 200)
        resp = self.client.post(
            reverse("tenants:parcels"),
            {
                "tenancy": str(self.tenancy.pk),
                "courier_name": "DHL",
                "tracking_ref": "DHL-9001",
                "description": "Textbooks box",
            },
        )
        self.assertEqual(resp.status_code, 302)
        parcel = ParcelDelivery.objects.get(tracking_ref="DHL-9001")
        self.assertEqual(parcel.status, ParcelDelivery.Status.WAITING)
        resp = self.client.post(reverse("tenants:parcel_pickup", kwargs={"pk": parcel.pk}))
        self.assertEqual(resp.status_code, 302)
        parcel.refresh_from_db()
        self.assertEqual(parcel.status, ParcelDelivery.Status.PICKED_UP)

        # 3. Incident & Rule-Violation Log
        resp = self.client.get(reverse("tenants:incidents"))
        self.assertEqual(resp.status_code, 200)
        resp = self.client.post(
            reverse("tenants:incidents"),
            {
                "tenancy": str(self.tenancy.pk),
                "category": "NOISE",
                "severity": "MEDIUM",
                "summary": "Loud music after 11pm",
                "action_taken": "Verbal warning",
            },
        )
        self.assertEqual(resp.status_code, 302)
        self.assertTrue(IncidentLog.objects.filter(summary="Loud music after 11pm").exists())

        # 4. Automated Late-Fee Rules & Grace Periods
        resp = self.client.post(
            reverse("payments:late_fees"),
            {
                "action": "save_policy",
                "hostel_id": str(self.hostel.pk),
                "late_fee_type": "FIXED",
                "late_fee_grace_days": "10",
                "late_fee_amount": "50.00",
            },
        )
        self.assertEqual(resp.status_code, 302)
        resp = self.client.post(reverse("payments:late_fees"), {"action": "apply_fees"})
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(LateFeeCharge.objects.filter(tenancy=self.tenancy).count(), 1)
        self.tenancy.refresh_from_db()
        self.assertEqual(self.tenancy.amount_due, Decimal("2050.00"))

        # 5. MoMo / Bank Statement CSV Auto-Reconciliation
        csv_bytes = b"Date,Phone,Name,Amount,Reference\n2026-01-10,0241112222,Ama Mensah,250.00,MOMO-8821\n"
        csv_upload = SimpleUploadedFile("statement.csv", csv_bytes, content_type="text/csv")
        resp = self.client.post(
            reverse("payments:reconcile"),
            {"action": "parse", "statement_csv": csv_upload},
        )
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Ama Mensah")
        resp = self.client.post(
            reverse("payments:reconcile"),
            {
                "action": "post_matched",
                "row_count": "1",
                "include_0": "on",
                "tenancy_0": str(self.tenancy.pk),
                "amount_0": "250.00",
                "ref_0": "MOMO-8821",
            },
        )
        self.assertEqual(resp.status_code, 302)
        self.assertTrue(Payment.objects.filter(reference_no="MOMO-8821", amount=Decimal("250.00")).exists())

        # 6. Expense Invoice Uploads & Vendor Statements
        receipt_img = SimpleUploadedFile("invoice.pdf", b"%PDF-1.4 sample", content_type="application/pdf")
        resp = self.client.post(
            reverse("payments:expenses"),
            {
                "hostel": str(self.hostel.pk),
                "category": "REPAIRS",
                "amount": "180.00",
                "expense_date": str(date.today()),
                "vendor_name": "Kwame Plumbing",
                "description": "Pipe fix",
                "receipt_file": receipt_img,
            },
        )
        self.assertEqual(resp.status_code, 302)
        exp = Expense.objects.get(vendor_name="Kwame Plumbing")
        self.assertTrue(bool(exp.receipt_file))
        resp = self.client.get(reverse("payments:vendors"))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Kwame Plumbing")

        # 7. Maintenance Before/After Photo Proof
        ticket = MaintenanceRequest.objects.create(
            tenancy=self.tenancy,
            title="Leaking sink",
            description="Sink pipe leaks",
        )
        after_img = SimpleUploadedFile("after.jpg", b"\xff\xd8\xff\xe0test", content_type="image/jpeg")
        resp = self.client.post(
            reverse("tenants:maintenance_update", kwargs={"pk": ticket.pk}),
            {
                "status": MaintenanceRequest.Status.RESOLVED,
                "priority": MaintenanceRequest.Priority.MEDIUM,
                "assigned_technician": "Kwame Plumbing",
                "repair_cost": "50.00",
                "resolution_notes": "Replaced washer",
                "resolved_photo": after_img,
            },
        )
        self.assertEqual(resp.status_code, 302)
        ticket.refresh_from_db()
        self.assertTrue(bool(ticket.resolved_photo))

        # 8. Resident Pulse Polls & Tenant Portal Vote
        resp = self.client.post(
            reverse("tenants:polls"),
            {"question": "How is the Wi-Fi speed this week?", "hostel": str(self.hostel.pk)},
        )
        self.assertEqual(resp.status_code, 302)
        poll = ResidentPoll.objects.get(question="How is the Wi-Fi speed this week?")
        self.client.force_login(self.tenant_user)
        resp = self.client.post(
            reverse("tenants:poll_vote", kwargs={"pk": poll.pk}),
            {"rating": "5", "comment": "Very fast!"},
        )
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(PollResponse.objects.filter(poll=poll, tenancy=self.tenancy, rating=5).count(), 1)

        # 9. Online Bed Reservation with Hold Deposit
        self.client.logout()
        resp = self.client.get(reverse("tenants:reserve_bed"))
        self.assertEqual(resp.status_code, 200)
        resp = self.client.post(
            reverse("tenants:reserve_bed"),
            {
                "room": str(self.room2.pk),
                "full_name": "Esi Nyarko",
                "phone": "0245556666",
                "email": "esi@test.com",
                "bed_label": "Bed B",
            },
        )
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(BedReservation.objects.filter(full_name="Esi Nyarko").exists())
        self.client.force_login(self.owner)
        resp = self.client.get(reverse("tenants:reservations"))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Esi Nyarko")

        # 10. Landlord / Property-Owner Payout Statements
        resp = self.client.post(
            reverse("payments:landlord_payouts"),
            {
                "hostel_id": str(self.hostel.pk),
                "landlord_name": "Nana Owusu",
                "landlord_email": "nana@example.com",
                "management_commission_pct": "10.00",
            },
        )
        self.assertEqual(resp.status_code, 302)
        resp = self.client.get(reverse("payments:landlord_payouts"))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Nana Owusu")

        # Master Feature Toggles: turning all 10 OFF redirects cleanly
        resp = self.client.post(
            reverse("hostels:save_feature_toggles"),
            {
                "current_academic_year": "2025/2026",
                "enable_public_registration": "on",
                # all 10 new toggles unchecked -> OFF
            },
        )
        self.assertEqual(resp.status_code, 302)
        cfg = SiteConfiguration.get_solo()
        self.assertFalse(cfg.enable_visitor_log)
        self.assertFalse(cfg.enable_parcel_desk)
        self.assertFalse(cfg.enable_incident_log)
        self.assertFalse(cfg.enable_late_fees)
        self.assertFalse(cfg.enable_statement_reconcile)
        self.assertFalse(cfg.enable_expense_invoices)
        self.assertFalse(cfg.enable_maintenance_proof)
        self.assertFalse(cfg.enable_resident_polls)
        self.assertFalse(cfg.enable_bed_reservations)
        self.assertFalse(cfg.enable_landlord_payouts)

        for url_name in [
            "tenants:visitors",
            "tenants:parcels",
            "tenants:incidents",
            "payments:late_fees",
            "payments:reconcile",
            "payments:vendors",
            "tenants:polls",
            "tenants:reserve_bed",
            "tenants:reservations",
            "payments:landlord_payouts",
        ]:
            self.assertEqual(self.client.get(reverse(url_name)).status_code, 302, f"{url_name} should redirect when OFF")
