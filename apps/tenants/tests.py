from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse

from apps.hostels.models import Hostel, Room
from apps.payments.models import DepositTransaction, Payment, PaymentMethod
from apps.tenants.models import Tenancy, normalize_ghana_phone

User = get_user_model()


class Phase1And2Tests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_superuser(
            email="owner@hostelflow.test",
            password="test-password-123",
            full_name="Test Owner",
        )
        call_command("seed_hostels")

    def test_seed_hostels_creates_three_hostels_with_correct_floor_config(self):
        self.assertEqual(Hostel.objects.count(), 3)
        hostel_a = Hostel.objects.get(name="Hostel A")
        hostel_b = Hostel.objects.get(name="Hostel B")
        hostel_c = Hostel.objects.get(name="Hostel C")
        self.assertTrue(hostel_a.has_multiple_floors)
        self.assertFalse(hostel_b.has_multiple_floors)
        self.assertFalse(hostel_c.has_multiple_floors)
        self.assertTrue(hostel_a.enable_deposits)
        self.assertTrue(hostel_b.enable_deposits)
        self.assertTrue(hostel_c.enable_deposits)

    def test_room_floor_validation(self):
        hostel_a = Hostel.objects.get(name="Hostel A")
        hostel_b = Hostel.objects.get(name="Hostel B")

        bad_multi = Room(hostel=hostel_a, floor=None, room_number="G9", capacity=2, rent_per_person=Decimal("2000.00"))
        with self.assertRaises(ValidationError):
            bad_multi.full_clean()

        bad_single = Room(hostel=hostel_b, floor="GROUND", room_number="B9", capacity=2, rent_per_person=Decimal("2000.00"))
        with self.assertRaises(ValidationError):
            bad_single.full_clean()

    def test_ghana_phone_normalization(self):
        self.assertEqual(normalize_ghana_phone("024 123 4567"), "+233241234567")
        self.assertEqual(normalize_ghana_phone("+233551234567"), "+233551234567")
        self.assertEqual(normalize_ghana_phone("233201234567"), "+233201234567")

    def test_public_self_registration_conditional_floor_and_rent_lock(self):
        hostel_a = Hostel.objects.get(name="Hostel A")
        hostel_b = Hostel.objects.get(name="Hostel B")
        room_g1 = Room.objects.get(hostel=hostel_a, room_number="G1")

        # HTMX hostel fields show Floor for Hostel A, omit Floor for Hostel B
        resp_a = self.client.get(reverse("tenants:register_hostel_fields"), {"hostel": hostel_a.id})
        self.assertContains(resp_a, 'name="floor"')

        resp_b = self.client.get(reverse("tenants:register_hostel_fields"), {"hostel": hostel_b.id})
        self.assertNotContains(resp_b, 'name="floor"')
        self.assertContains(resp_b, "Room B1")

        # Submit valid self-registration (no lease dates from tenant)
        resp = self.client.post(
            reverse("tenants:register"),
            {
                "hostel": hostel_a.id,
                "floor": "GROUND",
                "room": room_g1.id,
                "full_name": "Ama Serwaa",
                "phone": "024 987 6543",
                "email": "ama@example.com",
                "guardian_contact": "Kofi Serwaa 0201112222",
                "id_type": Tenancy.IDType.GHANA_CARD,
                "id_number": "GHA-001122334-5",
            },
        )
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Registration Received")

        tenancy = Tenancy.objects.get(full_name="Ama Serwaa")
        self.assertEqual(tenancy.amount_due, room_g1.rent_per_person)
        self.assertEqual(tenancy.phone_e164, "+233249876543")
        self.assertIsNone(tenancy.start_date)
        self.assertIsNone(tenancy.end_date)

        # Staff sets lease duration after registration
        self.client.force_login(self.owner)
        set_resp = self.client.post(
            reverse("tenants:set_lease", args=[tenancy.pk]),
            {"start_date": "2026-09-01", "end_date": "2027-06-30"},
        )
        self.assertEqual(set_resp.status_code, 302)
        tenancy.refresh_from_db()
        self.assertEqual(tenancy.start_date, date(2026, 9, 1))
        self.assertEqual(tenancy.end_date, date(2027, 6, 30))
        self.client.logout()

        # Duplicate active registration in same room should be blocked
        dup_resp = self.client.post(
            reverse("tenants:register"),
            {
                "hostel": hostel_a.id,
                "floor": "GROUND",
                "room": room_g1.id,
                "full_name": "  ama   serwaa ",
                "phone": "024 987 6543",
                "guardian_contact": "Kofi Serwaa 0201112222",
                "id_type": Tenancy.IDType.GHANA_CARD,
                "id_number": "GHA-001122334-5",
            },
        )
        self.assertContains(dup_resp, "already exists")
        self.assertEqual(Tenancy.objects.count(), 1)

    def test_end_to_end_payment_receipt_directory_and_rooms(self):
        room = Room.objects.get(room_number="G1")
        tenancy = Tenancy.objects.create(
            room=room,
            full_name="Kwame Mensah",
            phone_e164="+233241234567",
            email="kwame@example.com",
            guardian_contact="0209998888",
            id_type=Tenancy.IDType.GHANA_CARD,
            id_number="GHA-123456789-0",
            start_date=date(2026, 9, 1),
            end_date=date(2027, 6, 30),
        )
        self.client.force_login(self.owner)

        # Record Rent payment via view
        pay_resp = self.client.post(
            reverse("payments:create"),
            {
                "tenancy": tenancy.pk,
                "category": "RENT",
                "amount": "1000.00",
                "method": PaymentMethod.MOMO,
                "reference_no": "MOMO-5511",
                "payment_date": "2026-09-05",
            },
        )
        self.assertEqual(pay_resp.status_code, 302)
        payment = Payment.objects.get(tenancy=tenancy)

        # Receipt page renders
        receipt_resp = self.client.get(reverse("payments:receipt", args=[payment.pk]))
        self.assertEqual(receipt_resp.status_code, 200)
        self.assertContains(receipt_resp, payment.receipt_number)
        self.assertContains(receipt_resp, "1,400.00")

        # Record Deposit payment via view (must stay separate from rent)
        dep_resp = self.client.post(
            reverse("payments:create"),
            {
                "tenancy": tenancy.pk,
                "category": "DEPOSIT",
                "amount": "300.00",
                "method": PaymentMethod.CASH,
                "payment_date": "2026-09-05",
            },
        )
        self.assertEqual(dep_resp.status_code, 302)
        self.assertEqual(DepositTransaction.objects.filter(tenancy=tenancy).count(), 1)

        # Tenants directory & debtors filter
        list_resp = self.client.get(reverse("tenants:list"), {"filter": "debtors"})
        self.assertEqual(list_resp.status_code, 200)
        self.assertContains(list_resp, "Kwame Mensah")
        self.assertContains(list_resp, "https://wa.me/233241234567?text=")

        # Rooms occupancy view
        rooms_resp = self.client.get(reverse("hostels:rooms"))
        self.assertEqual(rooms_resp.status_code, 200)
        self.assertContains(rooms_resp, "Room G1")
        self.assertContains(rooms_resp, "1 / 2")

    def test_pwa_endpoints_and_dashboard_render(self):
        manifest_resp = self.client.get("/manifest.webmanifest")
        self.assertEqual(manifest_resp.status_code, 200)
        self.assertEqual(manifest_resp["Content-Type"], "application/manifest+json")

        sw_resp = self.client.get("/sw.js")
        self.assertEqual(sw_resp.status_code, 200)
        self.assertEqual(sw_resp["Service-Worker-Allowed"], "/")

        self.client.force_login(self.owner)
        dash_resp = self.client.get("/dashboard/")
        self.assertEqual(dash_resp.status_code, 200)
        self.assertContains(dash_resp, "Hostel A")
        self.assertContains(dash_resp, "Expected vs. Collected")

    def test_weekly_maintenance_reminders_auto_archive_and_idempotency(self):
        from datetime import timedelta
        from django.core import mail
        from django.utils import timezone
        from apps.notifications.models import ScheduledJobRun

        today = timezone.localdate()
        room_g1 = Room.objects.get(room_number="G1")
        room_b1 = Room.objects.get(room_number="B1")

        # 1. Debtor with email (should get reminder)
        Tenancy.objects.create(
            room=room_g1,
            full_name="Yaw Debtor",
            phone_e164="+233240001111",
            email="yaw@example.com",
            guardian_contact="0200001111",
            id_type=Tenancy.IDType.GHANA_CARD,
            id_number="GHA-111",
            start_date=today - timedelta(days=90),
            end_date=today - timedelta(days=5),  # Overdue
        )

        # 2. Paid-in-full tenancy > 30 days past end_date (should be auto-archived)
        old_paid = Tenancy.objects.create(
            room=room_b1,
            full_name="Akua Finished",
            phone_e164="+233240002222",
            email="akua@example.com",
            guardian_contact="0200002222",
            id_type=Tenancy.IDType.GHANA_CARD,
            id_number="GHA-222",
            start_date=today - timedelta(days=180),
            end_date=today - timedelta(days=40),
        )
        Payment.objects.create(
            tenancy=old_paid,
            amount=old_paid.amount_due,
            method=PaymentMethod.CASH,
            received_by=self.owner,
        )

        mail.outbox.clear()
        call_command("run_weekly_maintenance")

        old_paid.refresh_from_db()
        self.assertEqual(old_paid.status, Tenancy.Status.ARCHIVED)
        self.assertIsNotNone(old_paid.archived_at)
        self.assertEqual(ScheduledJobRun.objects.count(), 1)
        # 1 debtor reminder email + 1 owner weekly summary email
        self.assertEqual(len(mail.outbox), 2)

        # Running again in same ISO week should be a no-op (idempotent)
        call_command("run_weekly_maintenance")
        self.assertEqual(len(mail.outbox), 2)

    def test_owner_exports_csv_and_xlsx_and_blocks_caretaker(self):
        caretaker = User.objects.create_user(
            email="caretaker@hostelflow.test",
            password="test-password-123",
            full_name="Site Caretaker",
            role=User.Role.CARETAKER,
        )
        self.client.force_login(caretaker)
        resp_forbidden = self.client.get(reverse("payments:export", args=["debtors", "csv"]))
        self.assertEqual(resp_forbidden.status_code, 403)

        self.client.force_login(self.owner)
        csv_resp = self.client.get(reverse("payments:export", args=["tenants", "csv"]))
        self.assertEqual(csv_resp.status_code, 200)
        self.assertIn("text/csv", csv_resp["Content-Type"])

        xlsx_resp = self.client.get(reverse("payments:export", args=["payments", "xlsx"]))
        self.assertEqual(xlsx_resp.status_code, 200)
        self.assertIn("spreadsheetml.sheet", xlsx_resp["Content-Type"])

    def test_public_homepage_settings_portal_maintenance_and_expenses(self):
        from apps.payments.models import Expense
        from apps.tenants.models import MaintenanceRequest

        # 1. Public homepage renders live hostels
        home_resp = self.client.get("/")
        self.assertEqual(home_resp.status_code, 200)
        self.assertContains(home_resp, "Hostel A")
        self.assertContains(home_resp, "Register for a Room")

        # 2. Owner Settings portal works (create room + caretaker)
        self.client.force_login(self.owner)
        hostel_b = Hostel.objects.get(name="Hostel B")
        self.client.post(
            reverse("hostels:create_room"),
            {
                "hostel": hostel_b.id,
                "room_number": "B99",
                "capacity": "2",
                "rent_per_person": "2500.00",
            },
        )
        self.assertTrue(Room.objects.filter(hostel=hostel_b, room_number="B99").exists())

        # 3. Tenant Portal lookup & Maintenance ticket submission
        room = Room.objects.get(room_number="G1")
        tenancy = Tenancy.objects.create(
            room=room,
            full_name="Esi Portal",
            phone_e164="+233245551111",
            guardian_contact="0205551111",
            id_type=Tenancy.IDType.GHANA_CARD,
            id_number="GHA-555",
            start_date=date(2026, 9, 1),
            end_date=date(2027, 6, 30),
        )
        self.client.logout()
        # Public website has no Staff Sign In button and hostel cards show Complete Registration without Rent per Person
        home_resp = self.client.get(reverse("home"))
        self.assertContains(home_resp, "Complete Registration")
        self.assertNotContains(home_resp, "Rent per Person")
        self.assertNotContains(home_resp, "Staff Login")

        # Unauthenticated portal access redirects to dedicated Tenant Login page (/portal/login/)
        anon_portal = self.client.get(reverse("tenants:portal"))
        self.assertRedirects(anon_portal, reverse("tenants:portal_login"))

        # Staff cannot sign in on Tenant Portal Login
        staff_on_tenant_login = self.client.post(
            reverse("tenants:portal_login"),
            {"username": self.owner.email, "password": "test-password-123"},
        )
        self.assertEqual(staff_on_tenant_login.status_code, 200)
        self.assertContains(staff_on_tenant_login, "This login is for tenants")

        # Staff signs in at /staff using username (not email)
        self.assertEqual(self.owner.username, "owner")
        staff_email_fail = self.client.post(
            "/staff",
            {"username": self.owner.email, "password": "test-password-123"},
        )
        self.assertEqual(staff_email_fail.status_code, 200)
        self.assertContains(staff_email_fail, "Invalid username or password")

        staff_user_ok = self.client.post(
            "/staff",
            {"username": "owner", "password": "test-password-123"},
        )
        self.assertRedirects(staff_user_ok, "/dashboard/")
        self.client.logout()

        # Admin confirms registration -> creates tenant user & emails login credentials
        from django.core import mail
        self.client.force_login(self.owner)
        self.client.post(
            reverse("tenants:confirm_registration", args=[tenancy.pk]),
            {"email": "esi.portal@example.com"},
        )
        tenancy.refresh_from_db()
        self.assertTrue(tenancy.is_confirmed)
        self.assertIsNotNone(tenancy.user)
        self.assertEqual(tenancy.user.role, User.Role.TENANT)
        self.assertTrue(any("Your Tenant Portal Login Details" in m.subject for m in mail.outbox))

        # Tenant logs in and submits maintenance ticket on portal
        self.client.force_login(tenancy.user)
        portal_resp = self.client.post(
            reverse("tenants:portal"),
            {
                "action": "create_ticket",
                "title": "Broken fan switch",
                "description": "Fan switch sparks when pressed",
                "priority": "HIGH",
            },
        )
        self.assertEqual(portal_resp.status_code, 200)
        self.assertContains(portal_resp, "Esi Portal")
        self.assertEqual(MaintenanceRequest.objects.filter(tenancy=tenancy).count(), 1)

        # 4. Expenses & Net Profit on Dashboard
        self.client.force_login(self.owner)
        self.client.post(
            reverse("payments:expenses"),
            {
                "hostel": room.hostel_id,
                "category": Expense.Category.ELECTRICITY,
                "description": "ECG Prepaid",
                "amount": "450.00",
                "expense_date": "2026-10-01",
            },
        )
        self.assertEqual(Expense.objects.count(), 1)
        dash_resp = self.client.get("/dashboard/")
        self.assertContains(dash_resp, "450.00")
        self.assertContains(dash_resp, "Open Maintenance Ticket")

    def test_legal_pages_and_strict_template_quality_audit(self):
        from pathlib import Path
        from django.conf import settings

        priv_resp = self.client.get(reverse("privacy"))
        self.assertEqual(priv_resp.status_code, 200)
        self.assertContains(priv_resp, "Privacy Policy")

        terms_resp = self.client.get(reverse("terms"))
        self.assertEqual(terms_resp.status_code, 200)
        self.assertContains(terms_resp, "Terms and Conditions")

        forbidden_tokens = [
            "—",
            "rounded-full",
            "bg-gradient-",
            "purple-",
            "violet-",
            "indigo-",
            "animate-fade",
            "animate-pulse",
            "made with ai",
        ]
        templates_dir = Path(settings.BASE_DIR) / "templates"
        for html_file in templates_dir.rglob("*.html"):
            content = html_file.read_text(encoding="utf-8")
            lower = content.lower()
            for token in forbidden_tokens:
                self.assertNotIn(
                    token,
                    lower if token.isascii() else content,
                    f"Forbidden token '{token}' found in {html_file}",
                )

    def test_renewal_transfer_inspection_statement_posters_announcements_and_paystack(self):
        from apps.hostels.models import Announcement
        from apps.payments.models import OnlinePaymentAttempt
        from apps.payments.paystack import _finalize_paystack_reference
        from apps.tenants.models import RoomInspection

        room_g1 = Room.objects.get(room_number="G1")
        room_f1 = Room.objects.get(room_number="F1")
        tenancy = Tenancy.objects.create(
            room=room_g1,
            full_name="Kojo Antwi",
            phone_e164="+233241112233",
            email="kojo@example.com",
            guardian_contact="0201112233",
            id_type=Tenancy.IDType.GHANA_CARD,
            id_number="GHA-777",
            start_date=date(2026, 9, 1),
            end_date=date(2027, 6, 30),
        )
        self.client.force_login(self.owner)

        # 1. Room Transfer
        self.client.post(
            reverse("tenants:transfer", args=[tenancy.pk]),
            {"room": room_f1.id, "update_rent": "on"},
        )
        tenancy.refresh_from_db()
        self.assertEqual(tenancy.room_id, room_f1.id)

        # 2. Check-In Inspection
        self.client.post(
            reverse("tenants:inspection", args=[tenancy.pk]),
            {
                "inspection_type": RoomInspection.InspectionType.CHECK_IN,
                "keys_count": "2",
                "fan_ok": "on",
                "lights_ok": "on",
                "lock_ok": "on",
                "mattress_ok": "on",
                "walls_ok": "on",
                "notes": "Clean room",
            },
        )
        self.assertEqual(RoomInspection.objects.filter(tenancy=tenancy).count(), 1)

        # 3. Lease Renewal (archives old & creates new active tenancy)
        self.client.post(
            reverse("tenants:renew", args=[tenancy.pk]),
            {
                "room": room_f1.id,
                "start_date": "2027-07-01",
                "end_date": "2028-06-30",
                "archive_old": "on",
            },
        )
        tenancy.refresh_from_db()
        self.assertEqual(tenancy.status, Tenancy.Status.ARCHIVED)
        renewed = Tenancy.objects.active().get(full_name="Kojo Antwi")
        self.assertEqual(renewed.start_date, date(2027, 7, 1))

        # 4. Announcements & visibility on authenticated Tenant Portal
        self.client.post(
            reverse("hostels:announcements"),
            {"title": "Water Tank Cleaning", "body": "Saturday 8am", "hostel": ""},
        )
        self.assertEqual(Announcement.objects.count(), 1)
        self.client.post(
            reverse("tenants:confirm_registration", args=[renewed.pk]),
            {"email": "kojo.antwi@example.com"},
        )
        renewed.refresh_from_db()
        self.client.force_login(renewed.user)
        portal_resp = self.client.get(reverse("tenants:portal"))
        self.assertContains(portal_resp, "Water Tank Cleaning")
        self.client.force_login(self.owner)

        # 5. Monthly Statement & QR Posters
        stmt_resp = self.client.get(reverse("payments:monthly_statement"))
        self.assertEqual(stmt_resp.status_code, 200)
        self.assertContains(stmt_resp, "Monthly Financial Statement")

        posters_resp = self.client.get(reverse("hostels:posters"))
        self.assertEqual(posters_resp.status_code, 200)
        self.assertContains(posters_resp, "Scan to Register Your Room")

        # 6. Paystack finalization creates Payment & marks attempt SUCCESS
        attempt = OnlinePaymentAttempt.objects.create(
            tenancy=renewed,
            reference="HF-TESTREF01",
            amount=Decimal("500.00"),
        )
        finalized = _finalize_paystack_reference(
            attempt.reference, paid_amount_pesewas=50000, currency="GHS"
        )
        self.assertEqual(finalized.status, OnlinePaymentAttempt.Status.SUCCESS)
        self.assertIsNotNone(finalized.payment_id)
        self.assertEqual(Payment.objects.filter(tenancy=renewed).count(), 1)

    def test_bulk_room_creation_and_bulk_payment_recording(self):
        self.client.force_login(self.owner)
        hostel_a = Hostel.objects.get(name="Hostel A")

        # 1. Bulk create rooms G10..G14 on Ground Floor
        resp = self.client.post(
            reverse("hostels:bulk_create_rooms"),
            {
                "hostel": hostel_a.id,
                "floor": "GROUND",
                "prefix": "G",
                "start_number": "10",
                "end_number": "14",
                "capacity": "2",
                "rent_per_person": "2400.00",
            },
        )
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(
            Room.objects.filter(hostel=hostel_a, room_number__in=["G10", "G11", "G12", "G13", "G14"]).count(),
            5,
        )

        # 2. Bulk record payments for 2 tenants at once (1 Rent + 1 Deposit)
        room_g10 = Room.objects.get(hostel=hostel_a, room_number="G10")
        t1 = Tenancy.objects.create(
            room=room_g10,
            full_name="Tenant One",
            phone_e164="+233240000001",
            guardian_contact="0200000001",
            id_type=Tenancy.IDType.GHANA_CARD,
            id_number="GHA-001",
            start_date=date(2026, 9, 1),
            end_date=date(2027, 6, 30),
        )
        t2 = Tenancy.objects.create(
            room=room_g10,
            full_name="Tenant Two",
            phone_e164="+233240000002",
            guardian_contact="0200000002",
            id_type=Tenancy.IDType.GHANA_CARD,
            id_number="GHA-002",
            start_date=date(2026, 9, 1),
            end_date=date(2027, 6, 30),
        )

        bulk_resp = self.client.post(
            reverse("payments:bulk_create"),
            {
                "payment_date": "2026-09-10",
                f"amount_{t1.pk}": "1200.00",
                f"category_{t1.pk}": "RENT",
                f"method_{t1.pk}": PaymentMethod.MOMO,
                f"ref_{t1.pk}": "BATCH-1",
                f"amount_{t2.pk}": "300.00",
                f"category_{t2.pk}": "DEPOSIT",
                f"method_{t2.pk}": PaymentMethod.CASH,
                f"ref_{t2.pk}": "BATCH-DEP",
            },
        )
        self.assertEqual(bulk_resp.status_code, 302)
        self.assertEqual(Payment.objects.filter(tenancy=t1).count(), 1)
        self.assertEqual(DepositTransaction.objects.filter(tenancy=t2).count(), 1)

    def test_excel_import_and_resident_stay_leave_room_grid(self):
        from io import BytesIO
        import openpyxl
        from django.core.files.uploadedfile import SimpleUploadedFile
        from apps.tenants.models import RenewalDecision

        self.client.force_login(self.owner)

        # 1. Upload Rooms Excel (.xlsx)
        wb_rooms = openpyxl.Workbook()
        ws = wb_rooms.active
        ws.append(["Hostel", "Floor", "Room No.", "Capacity", "Rent"])
        ws.append(["Hostel A", "First", "F50", 2, 2600])
        buf_r = BytesIO()
        wb_rooms.save(buf_r)
        buf_r.seek(0)

        self.client.post(
            reverse("hostels:import_excel"),
            {
                "import_type": "rooms",
                "excel_file": SimpleUploadedFile("rooms.xlsx", buf_r.getvalue()),
            },
        )
        room_f50 = Room.objects.get(room_number="F50")
        self.assertEqual(room_f50.rent_per_person, Decimal("2600.00"))

        # 2. Upload Residents Excel (.xlsx) with end_date within 20 days (inside 1-month renewal window)
        from datetime import timedelta
        from django.utils import timezone
        soon_end = (timezone.localdate() + timedelta(days=20)).isoformat()
        far_end = (timezone.localdate() + timedelta(days=120)).isoformat()
        wb_res = openpyxl.Workbook()
        ws2 = wb_res.active
        ws2.append(["Hostel", "Room No.", "Full Name", "Phone", "Email", "Guardian", "ID Type", "ID No", "Start", "End"])
        ws2.append(["Hostel A", "G1", "Abena Stay", "0248881111", "abena@example.com", "Mum", "Ghana Card", "GHA-881", "2026-09-01", soon_end])
        ws2.append(["Hostel A", "G1", "Kweku Leave", "0248882222", "", "Dad", "Ghana Card", "GHA-882", "2026-09-01", soon_end])
        ws2.append(["Hostel A", "G2", "Yaw FarLease", "0248883333", "", "Uncle", "Ghana Card", "GHA-883", "2026-09-01", far_end])
        buf_res = BytesIO()
        wb_res.save(buf_res)
        buf_res.seek(0)

        self.client.post(
            reverse("hostels:import_excel"),
            {
                "import_type": "residents",
                "excel_file": SimpleUploadedFile("residents.xlsx", buf_res.getvalue()),
            },
        )
        abena = Tenancy.objects.get(full_name="Abena Stay")
        kweku = Tenancy.objects.get(full_name="Kweku Leave")

        # Pay Kweku in full so opting out removes him from current residents immediately
        Payment.objects.create(
            tenancy=kweku,
            amount=kweku.amount_due,
            method=PaymentMethod.CASH,
            received_by=self.owner,
        )

        # 3. Confirm tenant accounts for Yaw, Abena, and Kweku
        yaw = Tenancy.objects.get(full_name="Yaw FarLease")
        self.client.post(reverse("tenants:confirm_registration", args=[yaw.pk]), {"email": "yaw.far@example.com"})
        self.client.post(reverse("tenants:confirm_registration", args=[abena.pk]), {"email": "abena@example.com"})
        self.client.post(reverse("tenants:confirm_registration", args=[kweku.pk]), {"email": "kweku@example.com"})
        yaw.refresh_from_db()
        abena.refresh_from_db()
        kweku.refresh_from_db()

        # 3a. Resident with 120 days left should NOT see Next Term Decision section
        self.client.force_login(yaw.user)
        far_resp = self.client.get(reverse("tenants:portal"))
        self.assertNotContains(far_resp, "Next Term Decision: Stay or Move Out")

        # 3b. Resident within 31 days sees ONLY their hostel's rooms (Hostel A, NOT Hostel B)
        self.client.force_login(abena.user)
        soon_resp = self.client.get(reverse("tenants:portal"))
        self.assertContains(soon_resp, "Next Term Decision: Stay or Move Out")
        self.assertContains(soon_resp, "Rm F50")
        self.assertNotContains(soon_resp, "Rm B1")

        # 3c. Resident opts to STAY and picks different available room (F50) in their hostel
        stay_resp = self.client.post(
            reverse("tenants:portal"),
            {
                "action": "renewal_stay",
                "preferred_room": str(room_f50.pk),
            },
        )
        self.assertEqual(stay_resp.status_code, 200)
        self.assertContains(stay_resp, "Room F50")
        decision = RenewalDecision.objects.get(tenancy=abena)
        self.assertEqual(decision.decision, RenewalDecision.Decision.STAY)
        self.assertEqual(decision.preferred_room_id, room_f50.pk)

        # 4. Resident opts to LEAVE -> immediately archived / removed from current residents
        self.client.force_login(kweku.user)
        leave_resp = self.client.post(
            reverse("tenants:portal"),
            {
                "action": "renewal_leave",
            },
        )
        self.assertEqual(leave_resp.status_code, 200)
        kweku.refresh_from_db()
        self.assertEqual(kweku.status, Tenancy.Status.ARCHIVED)

        # 5. Owner approves Abena's renewal into Room F50
        self.client.force_login(self.owner)
        self.client.post(
            reverse("tenants:process_renewal", args=[decision.pk]),
            {"start_date": "2027-07-01", "end_date": "2028-06-30"},
        )
        abena.refresh_from_db()
        self.assertEqual(abena.status, Tenancy.Status.ARCHIVED)
        new_abena = Tenancy.objects.active().get(full_name="Abena Stay")
        self.assertEqual(new_abena.room_id, room_f50.pk)
        self.assertEqual(new_abena.amount_due, Decimal("2600.00"))

    def test_four_roles_group_and_individual_rbac_password_reset_and_announcement_datetime(self):
        finance = User.objects.create_user(
            email="finance@hostel.test",
            password="password123",
            full_name="Fiifi Finance",
            role=User.Role.FINANCE_OFFICER,
        )
        secretary = User.objects.create_user(
            email="secretary@hostel.test",
            password="password123",
            full_name="Serwaa Secretary",
            role=User.Role.SECRETARY,
        )
        supervisor = User.objects.create_user(
            email="supervisor@hostel.test",
            password="password123",
            full_name="Sam Supervisor",
            role=User.Role.SUPERVISOR,
        )

        # Finance Officer can access expenses & exports, but NOT settings or publishing announcements
        self.client.force_login(finance)
        self.assertEqual(self.client.get(reverse("payments:expenses")).status_code, 200)
        self.assertEqual(self.client.get(reverse("payments:export", args=["tenants", "csv"])).status_code, 200)
        self.assertEqual(self.client.get(reverse("hostels:settings")).status_code, 403)
        self.assertEqual(
            self.client.post(reverse("hostels:announcements"), {"title": "Test", "body": "Hi"}).status_code,
            403,
        )

        # Secretary can publish announcements with event_at (shows 'By Hostel Manager', NOT personal name)
        # but CANNOT access finance expenses or settings
        self.client.force_login(secretary)
        self.assertEqual(self.client.get(reverse("payments:expenses")).status_code, 403)
        ann_resp = self.client.post(
            reverse("hostels:announcements"),
            {
                "title": "Water Tank Cleaning",
                "body": "Starts early morning",
                "event_at": "2026-12-10T08:30",
            },
            follow=True,
        )
        self.assertEqual(ann_resp.status_code, 200)
        self.assertContains(ann_resp, "By Hostel Manager")
        self.assertContains(ann_resp, "10 Dec 2026")
        self.assertNotContains(ann_resp, "By Serwaa Secretary")

        # Supervisor sees Dashboard overview but cannot record expenses or publish announcements
        self.client.force_login(supervisor)
        self.assertEqual(self.client.get("/dashboard/").status_code, 200)
        self.assertEqual(self.client.get(reverse("payments:expenses")).status_code, 403)

        # Admin resets Supervisor's password and grants single-account finance override
        self.client.force_login(self.owner)
        self.client.post(
            reverse("hostels:reset_staff_password", args=[supervisor.pk]),
            {"new_password": "new-strong-password-99"},
        )
        supervisor.refresh_from_db()
        self.assertTrue(supervisor.check_password("new-strong-password-99"))

        # Admin cannot reset their own password via staff management
        self.client.post(
            reverse("hostels:reset_staff_password", args=[self.owner.pk]),
            {"new_password": "should-not-change-123"},
        )
        self.owner.refresh_from_db()
        self.assertFalse(self.owner.check_password("should-not-change-123"))

        self.client.post(
            reverse("hostels:save_user_rbac", args=[supervisor.pk]),
            {"role": User.Role.SUPERVISOR, "perm_can_manage_finance": "allow", "perm_can_manage_comms": "inherit"},
        )
        supervisor.refresh_from_db()
        self.assertTrue(supervisor.can_manage_finance)
        self.assertFalse(supervisor.can_manage_comms)

    def test_security_deposit_billing_and_inspection_damage_billing(self):
        from apps.tenants.models import RoomInspection

        self.client.force_login(self.owner)
        hostel_a = Hostel.objects.get(name="Hostel A")
        hostel_a.default_deposit = Decimal("300.00")
        hostel_a.save(update_fields=["default_deposit"])

        room_g1 = Room.objects.get(hostel=hostel_a, room_number="G1")
        tenancy = Tenancy.objects.create(
            room=room_g1,
            full_name="Akosua Deposit",
            phone_e164="+233249991122",
            guardian_contact="0209991122",
            id_type=Tenancy.IDType.GHANA_CARD,
            id_number="GHA-991",
        )
        # Auto-billed default_deposit from hostel
        self.assertEqual(tenancy.deposit_due, Decimal("300.00"))

        # Owner updates deposit_due via bill-deposit endpoint
        self.client.post(reverse("tenants:bill_deposit", args=[tenancy.pk]), {"deposit_due": "400.00"})
        tenancy.refresh_from_db()
        self.assertEqual(tenancy.deposit_due, Decimal("400.00"))

        # Tenant pays GH₵ 150.00 toward deposit
        DepositTransaction.objects.create(
            tenancy=tenancy,
            tx_type=DepositTransaction.TxType.COLLECTED,
            amount=Decimal("150.00"),
            method=PaymentMethod.MOMO,
            recorded_by=self.owner,
        )

        # Check-out inspection bills GH₵ 200.00 damage with auto-deduct from deposit
        self.client.post(
            reverse("tenants:inspection", args=[tenancy.pk]),
            {
                "inspection_type": RoomInspection.InspectionType.CHECK_OUT,
                "keys_count": "1",
                "damage_charge": "200.00",
                "deduct_from_deposit": "on",
                "notes": "Cracked wardrobe door",
            },
        )
        insp = RoomInspection.objects.get(tenancy=tenancy)
        self.assertEqual(insp.damage_charge, Decimal("200.00"))
        self.assertEqual(insp.damage_paid, Decimal("150.00"))
        self.assertEqual(insp.damage_balance, Decimal("50.00"))

        fin = Tenancy.objects.with_financials().get(pk=tenancy.pk)
        self.assertEqual(fin.deposit_held, Decimal("0.00"))
        self.assertEqual(fin.damage_balance_total, Decimal("50.00"))

        # Tenant pays remaining GH₵ 50.00 damage balance directly
        self.client.post(
            reverse("tenants:pay_inspection_charge", args=[tenancy.pk, insp.pk]),
            {"amount": "50.00", "source": "DIRECT"},
        )
        insp.refresh_from_db()
        self.assertEqual(insp.damage_balance, Decimal("0.00"))

        # Admin confirms Akosua's registration so she can sign in to her private portal
        self.client.post(reverse("tenants:confirm_registration", args=[tenancy.pk]), {"email": "akosua@example.com"})
        tenancy.refresh_from_db()

        # Tenant portal displays security deposit billed/paid status, history, and inspection bill
        self.client.force_login(tenancy.user)
        portal_resp = self.client.get(reverse("tenants:portal"))
        self.assertContains(portal_resp, "Security Deposit (Caution Fee)")
        self.assertContains(portal_resp, "Partially Paid")
        self.assertContains(portal_resp, "400.00")
        self.assertContains(portal_resp, "150.00")
        self.assertContains(portal_resp, "Cracked wardrobe door")
        self.assertContains(portal_resp, "Make Payment")

        # Voiding without a reason is blocked
        self.client.force_login(self.owner)
        self.client.post(reverse("tenants:void_inspection", args=[tenancy.pk, insp.pk]), {"reason": ""})
        insp.refresh_from_db()
        self.assertFalse(insp.is_voided)

        # Voiding with a reason marks voided, zeroes damage totals, and restores auto-deducted deposit held
        self.client.post(
            reverse("tenants:void_inspection", args=[tenancy.pk, insp.pk]),
            {"reason": "Billed wrong room by mistake"},
        )
        insp.refresh_from_db()
        self.assertTrue(insp.is_voided)
        self.assertEqual(insp.void_reason, "Billed wrong room by mistake")
        self.assertEqual(insp.damage_balance, Decimal("0.00"))

        fin_after_void = Tenancy.objects.with_financials().get(pk=tenancy.pk)
        self.assertEqual(fin_after_void.damage_billed, Decimal("0.00"))
        self.assertEqual(fin_after_void.deposit_held, Decimal("150.00"))

        # Staff Tenants & Debtors list shows Deposit Due badge clearly
        list_resp = self.client.get(reverse("tenants:list"))
        self.assertContains(list_resp, "Deposit Due: GH₵ 250.00")

        # Tenant portal hides voided inspection charge and submits manual payment for staff verification (no self-credit)
        self.client.force_login(tenancy.user)
        portal_after = self.client.get(reverse("tenants:portal"))
        self.assertNotContains(portal_after, "Cracked wardrobe door")
        self.assertContains(portal_after, "Make an Online Payment")

        pay_resp = self.client.post(
            reverse("payments:portal_pay_now", args=[tenancy.pk]),
            {
                "category": "DEPOSIT",
                "method": PaymentMethod.MOMO,
                "amount": "250.00",
                "payer_reference": "MOMO-DEP-999",
            },
            follow=True,
        )
        self.assertEqual(pay_resp.status_code, 200)
        self.assertContains(pay_resp, "Payment reference submitted")

        # Balance must remain unchanged until Finance/Admin approves the pending submission
        fin_before_approval = Tenancy.objects.with_financials().get(pk=tenancy.pk)
        self.assertEqual(fin_before_approval.deposit_collected, Decimal("150.00"))
        self.assertEqual(fin_before_approval.deposit_balance, Decimal("250.00"))

        from apps.payments.models import OnlinePaymentAttempt

        pending_attempt = OnlinePaymentAttempt.objects.get(
            tenancy=tenancy, payer_reference="MOMO-DEP-999", status=OnlinePaymentAttempt.Status.PENDING
        )
        self.client.force_login(self.owner)
        approve_resp = self.client.post(
            reverse("payments:portal_review", args=[pending_attempt.pk]),
            {"decision": "approve"},
        )
        self.assertEqual(approve_resp.status_code, 302)

        fin_paid = Tenancy.objects.with_financials().get(pk=tenancy.pk)
        self.assertEqual(fin_paid.deposit_collected, Decimal("400.00"))
        self.assertEqual(fin_paid.deposit_balance, Decimal("0.00"))

    def test_reject_renewal_tenant_accounts_and_finance_officer_restrictions(self):
        from apps.tenants.models import RenewalDecision

        finance = User.objects.create_user(
            email="fin.restrict@hostel.test",
            username="finrestrict",
            password="password123",
            full_name="Finance Restrict",
            role=User.Role.FINANCE_OFFICER,
        )
        hostel_a = Hostel.objects.get(name="Hostel A")
        room_g1 = Room.objects.get(hostel=hostel_a, room_number="G1")

        # Paid-in-full move-out tenant vs billed move-out tenant vs renewal stay tenant
        t_unbilled_leave = Tenancy.objects.create(
            room=room_g1,
            full_name="Clear Leave",
            phone_e164="+233247771111",
            email="clear.leave@example.com",
            guardian_contact="0207771111",
            id_type=Tenancy.IDType.GHANA_CARD,
            id_number="GHA-771",
            deposit_due=Decimal("0.00"),
        )
        Payment.objects.create(
            tenancy=t_unbilled_leave,
            amount=t_unbilled_leave.amount_due,
            method=PaymentMethod.CASH,
            received_by=self.owner,
        )
        t_billed_leave = Tenancy.objects.create(
            room=room_g1,
            full_name="Billed Leave",
            phone_e164="+233247772222",
            email="billed.leave@example.com",
            guardian_contact="0207772222",
            id_type=Tenancy.IDType.GHANA_CARD,
            id_number="GHA-772",
        )
        t_stay = Tenancy.objects.create(
            room=room_g1,
            full_name="Stay Reject",
            phone_e164="+233247773333",
            email="stay.reject@example.com",
            guardian_contact="0207773333",
            id_type=Tenancy.IDType.GHANA_CARD,
            id_number="GHA-773",
        )
        RenewalDecision.objects.create(tenancy=t_unbilled_leave, decision=RenewalDecision.Decision.LEAVE)
        RenewalDecision.objects.create(tenancy=t_billed_leave, decision=RenewalDecision.Decision.LEAVE)
        d_stay = RenewalDecision.objects.create(tenancy=t_stay, decision=RenewalDecision.Decision.STAY, preferred_room=room_g1)

        # Finance Officer cannot view QR posters, doesn't see Registration/Tenant Portal links, and only sees billed move-outs
        self.client.force_login(finance)
        self.assertEqual(self.client.get(reverse("hostels:posters")).status_code, 403)
        dash_fin = self.client.get("/dashboard/")
        self.assertNotContains(dash_fin, "QR Code Posters")
        self.assertNotContains(dash_fin, "Registration Form")
        self.assertContains(dash_fin, "Public Website")

        ren_fin = self.client.get(reverse("tenants:renewals"))
        self.assertContains(ren_fin, "Billed Leave")
        self.assertNotContains(ren_fin, "Clear Leave")

        # Admin rejects renewal request with reason and checks Tenant Accounts page
        self.client.force_login(self.owner)
        self.client.post(
            reverse("tenants:process_renewal", args=[d_stay.pk]),
            {"decision_action": "reject", "reject_reason": "Room reserved for renovation"},
        )
        d_stay.refresh_from_db()
        self.assertEqual(d_stay.status, RenewalDecision.Status.REJECTED)
        self.assertIn("Room reserved for renovation", d_stay.notes)

        acct_resp = self.client.get(reverse("tenants:accounts"))
        self.assertEqual(acct_resp.status_code, 200)
        self.assertContains(acct_resp, "Tenant Portal Accounts")

        # Finance Officer cannot send email reminders directly, but can reassign to Secretary
        from django.core import mail
        from apps.tenants.models import SecretaryTask

        secretary = User.objects.create_user(
            email="sec.followup@hostel.test",
            username="secfollowup",
            password="password123",
            full_name="Secretary FollowUp",
            role=User.Role.SECRETARY,
        )
        self.client.force_login(finance)
        self.assertEqual(
            self.client.post(reverse("tenants:send_email_reminder", args=[t_billed_leave.pk])).status_code,
            403,
        )
        self.client.post(
            reverse("tenants:reassign_secretary", args=[t_billed_leave.pk]),
            {"note": "Follow up on outstanding balance"},
        )
        task = SecretaryTask.objects.get(tenancy=t_billed_leave)
        self.assertEqual(task.status, SecretaryTask.Status.OPEN)

        # Secretary sees reassigned task on Notice Board and sends email reminder (auto-completing task)
        self.client.force_login(secretary)
        ann_resp = self.client.get(reverse("hostels:announcements"))
        self.assertContains(ann_resp, "Follow up on outstanding balance")
        mail.outbox.clear()
        self.client.post(reverse("tenants:send_email_reminder", args=[t_billed_leave.pk]))
        self.assertEqual(len(mail.outbox), 1)
        task.refresh_from_db()
        self.assertEqual(task.status, SecretaryTask.Status.DONE)

        # Analytics & Reports page is restricted to finance roles (Secretary gets 403, Finance gets 200)
        self.assertEqual(self.client.get(reverse("payments:analytics")).status_code, 403)
        self.client.force_login(finance)
        analytics_resp = self.client.get(reverse("payments:analytics"))
        self.assertEqual(analytics_resp.status_code, 200)
        self.assertContains(analytics_resp, "hf-report-sheet")

        # Overpayment protection on Rent payment
        before_count = Payment.objects.filter(tenancy=t_billed_leave).count()
        self.client.post(
            reverse("payments:create"),
            {
                "tenancy": str(t_billed_leave.pk),
                "category": "RENT",
                "amount": "999999.00",
                "method": PaymentMethod.MOMO,
                "payment_date": "2026-10-01",
            },
        )
        self.assertEqual(Payment.objects.filter(tenancy=t_billed_leave).count(), before_count)

    def test_tenant_account_modify_email_center_my_activity_and_messaging_portal(self):
        from apps.notifications.models import ActivityLog, DirectMessage, EmailMessage

        secretary = User.objects.create_user(
            email="sec.mail@hostel.test",
            username="secmail",
            password="password123",
            full_name="Secretary Mail",
            role=User.Role.SECRETARY,
        )
        finance = User.objects.create_user(
            email="fin.mail@hostel.test",
            username="finmail",
            password="password123",
            full_name="Finance Mail",
            role=User.Role.FINANCE_OFFICER,
        )
        hostel_a = Hostel.objects.get(name="Hostel A")
        room_g1 = Room.objects.get(hostel=hostel_a, room_number="G1")
        tenancy = Tenancy.objects.create(
            room=room_g1,
            full_name="Yaw Account",
            phone_e164="+233241002003",
            email="yaw.old@example.com",
            guardian_contact="0201002003",
            id_type=Tenancy.IDType.GHANA_CARD,
            id_number="GHA-100",
        )

        # 1. Admin confirms and then modifies tenant account details on /tenant-accounts/
        self.client.force_login(self.owner)
        self.client.post(reverse("tenants:confirm_registration", args=[tenancy.pk]), {"email": "yaw.old@example.com"})
        tenancy.refresh_from_db()
        tenant_user = tenancy.user

        self.client.post(
            reverse("tenants:update_tenant_account", args=[tenant_user.pk]),
            {
                "full_name": "Yaw Updated",
                "email": "yaw.new@example.com",
                "phone": "0249008007",
                "new_password": "",
            },
        )
        tenant_user.refresh_from_db()
        tenancy.refresh_from_db()
        self.assertEqual(tenant_user.full_name, "Yaw Updated")
        self.assertEqual(tenant_user.email, "yaw.new@example.com")
        self.assertEqual(tenancy.email, "yaw.new@example.com")

        # 2. Secretary Email Center (Draft -> Sent) & Finance Officer blocked
        self.client.force_login(finance)
        self.assertEqual(self.client.get(reverse("notifications:emails")).status_code, 403)

        self.client.force_login(secretary)
        self.client.post(
            reverse("notifications:emails"),
            {
                "recipient_type": EmailMessage.RecipientType.SINGLE_TENANT,
                "recipient_tenancy": str(tenancy.pk),
                "subject": "Room Key Notice",
                "body": "Please pick up your spare key.",
                "submit_action": "draft",
            },
        )
        draft = EmailMessage.objects.get(subject="Room Key Notice")
        self.assertEqual(draft.status, EmailMessage.Status.DRAFT)

        self.client.post(reverse("notifications:send_draft", args=[draft.pk]))
        draft.refresh_from_db()
        self.assertEqual(draft.status, EmailMessage.Status.SENT)

        # 3. Messaging Portal & My Activity work for Tenants AND Staff
        self.client.force_login(tenant_user)
        msg_resp = self.client.post(
            reverse("notifications:messages"),
            {"recipient": str(secretary.pk), "body": "Hello Secretary, quick question!"},
            follow=True,
        )
        self.assertEqual(msg_resp.status_code, 200)
        self.assertContains(msg_resp, "Hello Secretary, quick question!")
        self.assertEqual(DirectMessage.objects.filter(sender=tenant_user, recipient=secretary).count(), 1)

        # Reaction toggle & Mark Unread on Messaging Portal
        dm = DirectMessage.objects.get(sender=tenant_user, recipient=secretary)
        self.client.force_login(secretary)
        self.client.post(reverse("notifications:react_message", args=[dm.pk]), {"reaction": "like"})
        dm.refresh_from_db()
        self.assertIn(str(secretary.id), dm.reactions.get("like", []))

        self.client.post(reverse("notifications:mark_thread_unread", args=[tenant_user.pk]))
        dm.refresh_from_db()
        self.assertFalse(dm.is_read)

        self.client.force_login(tenant_user)
        act_resp = self.client.get(reverse("notifications:my_activity"))
        self.assertEqual(act_resp.status_code, 200)
        self.assertContains(act_resp, "Sent message to Secretary Mail")
        self.assertTrue(ActivityLog.objects.filter(user=tenant_user).exists())
