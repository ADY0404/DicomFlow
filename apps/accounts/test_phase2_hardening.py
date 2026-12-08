from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse

from apps.hostels.models import Hostel, Room
from apps.payments.models import Expense, Payment, PaymentMethod
from apps.tenants.models import MaintenanceRequest, Tenancy

User = get_user_model()


class Phase2HardeningTests(TestCase):
    def setUp(self):
        cache.clear()
        self.owner = User.objects.create_superuser(
            email="owner@p2.test",
            username="p2owner",
            password="OwnerStrongPassword!99",
            full_name="P2 Owner",
        )
        self.finance = User.objects.create_user(
            email="finance@p2.test",
            username="p2finance",
            password="StaffStrongPassword!99",
            full_name="P2 Finance",
            role=User.Role.FINANCE_OFFICER,
        )
        self.secretary = User.objects.create_user(
            email="secretary@p2.test",
            username="p2secretary",
            password="StaffStrongPassword!99",
            full_name="P2 Secretary",
            role=User.Role.SECRETARY,
        )
        self.supervisor = User.objects.create_user(
            email="supervisor@p2.test",
            username="p2supervisor",
            password="StaffStrongPassword!99",
            full_name="P2 Supervisor",
            role=User.Role.SUPERVISOR,
        )
        self.tenant = User.objects.create_user(
            email="tenant@p2.test",
            username="p2tenant",
            password="TenantStrongPassword!99",
            full_name="P2 Tenant",
            role=User.Role.TENANT,
        )

        self.hostel_a = Hostel.objects.create(name="Alpha Hostel", has_multiple_floors=False)
        self.hostel_b = Hostel.objects.create(name="Beta Hostel", has_multiple_floors=False)
        self.room_a = Room.objects.create(
            hostel=self.hostel_a, floor=None, room_number="A1", capacity=1, rent_per_person=Decimal("1200.00")
        )
        self.room_b = Room.objects.create(
            hostel=self.hostel_b, floor=None, room_number="B1", capacity=2, rent_per_person=Decimal("1500.00")
        )
        self.tenancy_a = Tenancy.objects.create(
            user=self.tenant,
            room=self.room_a,
            full_name="Alpha Resident",
            phone_e164="+233241111111",
            email="tenant@p2.test",
            guardian_contact="0201111111",
            id_type=Tenancy.IDType.GHANA_CARD,
            id_number="GHA-100000001-1",
            start_date=date(2026, 9, 1),
            end_date=date(2027, 6, 30),
            amount_due=Decimal("1200.00"),
            is_confirmed=True,
        )
        self.tenancy_b = Tenancy.objects.create(
            room=self.room_b,
            full_name="Beta Resident",
            phone_e164="+233242222222",
            email="beta@p2.test",
            guardian_contact="0202222222",
            id_type=Tenancy.IDType.GHANA_CARD,
            id_number="GHA-200000002-2",
            start_date=date(2026, 9, 1),
            end_date=date(2027, 6, 30),
            amount_due=Decimal("1500.00"),
            is_confirmed=True,
        )
        Payment.objects.create(
            tenancy=self.tenancy_a, amount=Decimal("600.00"), method=PaymentMethod.MOMO, received_by=self.owner
        )
        Payment.objects.create(
            tenancy=self.tenancy_b, amount=Decimal("700.00"), method=PaymentMethod.CASH, received_by=self.owner
        )
        Expense.objects.create(
            hostel=self.hostel_a, description="Alpha Paint", amount=Decimal("100.00"), recorded_by=self.owner
        )
        Expense.objects.create(
            hostel=self.hostel_b, description="Beta Paint", amount=Decimal("200.00"), recorded_by=self.owner
        )
        MaintenanceRequest.objects.create(tenancy=self.tenancy_a, title="Alpha Fan", description="Broken")
        MaintenanceRequest.objects.create(tenancy=self.tenancy_b, title="Beta Pipe", description="Leaking")

    # I1: Hostel scoping enforced across views and exports
    def test_i1_hostel_scoping_enforced_for_assigned_staff(self):
        self.finance.assigned_hostels.add(self.hostel_a)
        self.client.force_login(self.finance)

        # Tenants list only shows Alpha Resident
        t_resp = self.client.get(reverse("tenants:list"))
        self.assertContains(t_resp, "Alpha Resident")
        self.assertNotContains(t_resp, "Beta Resident")

        # Detail view for Beta Resident is 403
        self.assertEqual(self.client.get(reverse("tenants:detail", args=[self.tenancy_b.pk])).status_code, 403)
        self.assertEqual(self.client.get(reverse("tenants:detail", args=[self.tenancy_a.pk])).status_code, 200)

        # Payments list & expenses list scoped to Alpha Hostel
        p_resp = self.client.get(reverse("payments:list"))
        self.assertContains(p_resp, "Alpha Resident")
        self.assertNotContains(p_resp, "Beta Resident")

        e_resp = self.client.get(reverse("payments:expenses"))
        self.assertContains(e_resp, "Alpha Paint")
        self.assertNotContains(e_resp, "Beta Paint")

        # CSV export scoped to Alpha Hostel
        exp_resp = self.client.get(reverse("payments:export", args=["payments", "csv"]))
        self.assertEqual(exp_resp.status_code, 200)
        csv_text = exp_resp.content.decode("utf-8")
        self.assertIn("Alpha Resident", csv_text)
        self.assertNotIn("Beta Resident", csv_text)

        # Rooms view scoped to Alpha Hostel
        r_resp = self.client.get(reverse("hostels:rooms"))
        self.assertContains(r_resp, "Alpha Hostel")
        self.assertNotContains(r_resp, "Beta Hostel")

    # I2: Authenticated HTML pages send Cache-Control: private, no-store
    def test_i2_authenticated_html_sets_no_store_cache_control(self):
        self.client.force_login(self.owner)
        resp = self.client.get(reverse("dashboard"))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.get("Cache-Control"), "private, no-store")

    # I3: Login throttling and password validators
    def test_i3_staff_login_throttled_after_five_failures(self):
        url = reverse("login")
        for _ in range(5):
            r = self.client.post(url, {"username": "p2owner", "password": "wrong-password"})
            self.assertEqual(r.status_code, 200)
        locked = self.client.post(url, {"username": "p2owner", "password": "OwnerStrongPassword!99"})
        self.assertEqual(locked.status_code, 429)
        self.assertContains(locked, "Too many failed login attempts", status_code=429)

    def test_i3_weak_password_rejected_by_create_staff(self):
        self.client.force_login(self.owner)
        self.client.post(
            reverse("hostels:create_staff"),
            {
                "full_name": "Weak Pass User",
                "email": "weak@p2.test",
                "password": "password123",
                "role": User.Role.SUPERVISOR,
            },
        )
        self.assertFalse(User.objects.filter(email="weak@p2.test").exists())

    # I4: Unconfirmed registrations don't consume vacancies, and public registration is IP-throttled
    def test_i4_unconfirmed_registration_does_not_fill_room_and_rate_limit_applies(self):
        # room_b has capacity 2 and 1 confirmed tenant -> 1 vacancy
        occ_before = Room.objects.with_occupancy().get(pk=self.room_b.pk)
        self.assertEqual(occ_before.vacancies, 1)

        # Unconfirmed public registration must not reduce vacancies
        Tenancy.objects.create(
            room=self.room_b,
            full_name="Unconfirmed Spam",
            phone_e164="+233249999999",
            email="spam@p2.test",
            guardian_contact="0209999999",
            id_type=Tenancy.IDType.GHANA_CARD,
            id_number="GHA-999999999-9",
            is_confirmed=False,
        )
        occ_after = Room.objects.with_occupancy().get(pk=self.room_b.pk)
        self.assertEqual(occ_after.vacancies, 1)

        # Confirming into full room_a (capacity 1, already 1 confirmed) is blocked
        unconf_a = Tenancy.objects.create(
            room=self.room_a,
            full_name="Overflow Candidate",
            phone_e164="+233248888888",
            email="overflow@p2.test",
            guardian_contact="0208888888",
            id_type=Tenancy.IDType.GHANA_CARD,
            id_number="GHA-888888888-8",
            is_confirmed=False,
        )
        self.client.force_login(self.owner)
        self.client.post(reverse("tenants:confirm_registration", args=[unconf_a.pk]))
        unconf_a.refresh_from_db()
        self.assertFalse(unconf_a.is_confirmed)

        # Rate limit after 5 attempts from same IP
        cache.set("hf:reg_rate:127.0.0.1", 5, 600)
        self.client.logout()
        rl_resp = self.client.post(reverse("tenants:register"), {"hostel": str(self.hostel_b.pk)})
        self.assertEqual(rl_resp.status_code, 429)

    # Role-shaped dashboard: non-finance roles see Operations Overview with zero financial figures
    def test_role_shaped_dashboard_hides_financials_from_supervisor_and_secretary(self):
        for staff_user in (self.supervisor, self.secretary):
            self.client.force_login(staff_user)
            resp = self.client.get(reverse("dashboard"))
            self.assertEqual(resp.status_code, 200)
            self.assertContains(resp, "Operations Overview")
            self.assertNotContains(resp, "Total Billed")
            self.assertNotContains(resp, "Net Cash Flow")
            self.assertNotContains(resp, "Hostel Expenses")

        for fin_user in (self.owner, self.finance):
            self.client.force_login(fin_user)
            resp = self.client.get(reverse("dashboard"))
            self.assertEqual(resp.status_code, 200)
            self.assertContains(resp, "Executive Summary")
            self.assertContains(resp, "Total Billed")
            self.assertContains(resp, "Net Cash Flow")
            self.assertContains(resp, 'id="hostel-chart-data"')

    # Permission matrix: every key URL x every role
    def test_url_by_role_permission_matrix(self):
        matrix = [
            # (url, owner, finance, secretary, supervisor, tenant)
            (reverse("payments:list"), 200, 200, 403, 403, 403),
            (reverse("payments:create"), 200, 200, 403, 403, 403),
            (reverse("payments:expenses"), 200, 200, 403, 403, 403),
            (reverse("payments:monthly_statement"), 200, 200, 403, 403, 403),
            (reverse("payments:analytics"), 200, 200, 403, 403, 403),
            (reverse("payments:export", args=["payments", "csv"]), 200, 200, 403, 403, 403),
            (reverse("hostels:settings"), 200, 403, 403, 403, 403),
            (reverse("tenants:maintenance_list"), 200, 403, 200, 403, 403),
            (reverse("hostels:rooms"), 200, 200, 200, 200, 403),
            (reverse("hostels:announcements"), 200, 200, 200, 200, 403),
        ]
        roles = [self.owner, self.finance, self.secretary, self.supervisor, self.tenant]
        for url, *expected_codes in matrix:
            for user, expected in zip(roles, expected_codes):
                self.client.force_login(user)
                resp = self.client.get(url)
                self.assertEqual(
                    resp.status_code,
                    expected,
                    f"Expected {expected} for {user.role} on {url}, got {resp.status_code}",
                )

    def test_navigation_and_actions_hide_unauthorized_options_per_role(self):
        caretaker = User.objects.create_user(
            email="caretaker@p2.test",
            password="Str0ng!Password#2026",
            full_name="Caretaker User",
            role=User.Role.CARETAKER,
        )

        finance_only_urls = [
            reverse("payments:list"),
            reverse("payments:monthly_statement"),
            reverse("payments:analytics"),
            reverse("payments:expenses"),
            reverse("payments:approvals"),
            reverse("payments:utilities"),
            reverse("payments:payment_plans"),
        ]
        owner_only_urls = [
            reverse("hostels:import_excel"),
            reverse("payments:audit_log"),
            reverse("admin:index"),
        ]
        maint_url = reverse("tenants:maintenance_list")
        pay_create_url = reverse("payments:create")
        cashup_url = reverse("payments:cashup")

        # Secretary: no finance links, no Record Payment, no owner admin links; CAN see Maintenance
        self.client.force_login(self.secretary)
        sec_dash = self.client.get(reverse("dashboard"))
        for url in finance_only_urls + owner_only_urls + [pay_create_url, cashup_url]:
            self.assertNotContains(sec_dash, f'href="{url}"')
        self.assertContains(sec_dash, f'href="{maint_url}"')
        sec_detail = self.client.get(reverse("tenants:detail", args=[self.tenancy_a.pk]))
        self.assertNotContains(sec_detail, f'href="{pay_create_url}')

        # Supervisor: no finance links, no Record Payment, no Maintenance, no tenant-edit forms, no owner links
        self.client.force_login(self.supervisor)
        sup_dash = self.client.get(reverse("dashboard"))
        for url in finance_only_urls + owner_only_urls + [pay_create_url, cashup_url, maint_url]:
            self.assertNotContains(sup_dash, f'href="{url}"')
        sup_detail = self.client.get(reverse("tenants:detail", args=[self.tenancy_a.pk]))
        self.assertNotContains(sup_detail, f'href="{pay_create_url}')
        self.assertNotContains(sup_detail, reverse("tenants:set_lease", args=[self.tenancy_a.pk]))
        self.assertNotContains(sup_detail, reverse("tenants:renew", args=[self.tenancy_a.pk]))
        self.assertNotContains(sup_detail, reverse("tenants:inspection", args=[self.tenancy_a.pk]))

        # Finance Officer: sees finance links, does NOT see Maintenance, tenant-edit forms, or owner admin links
        self.client.force_login(self.finance)
        fin_dash = self.client.get(reverse("dashboard"))
        self.assertContains(fin_dash, f'href="{reverse("payments:list")}"')
        for url in owner_only_urls + [maint_url]:
            self.assertNotContains(fin_dash, f'href="{url}"')
        fin_detail = self.client.get(reverse("tenants:detail", args=[self.tenancy_a.pk]))
        self.assertContains(fin_detail, f'href="{pay_create_url}')
        self.assertNotContains(fin_detail, reverse("tenants:set_lease", args=[self.tenancy_a.pk]))
        self.assertNotContains(fin_detail, reverse("tenants:renew", args=[self.tenancy_a.pk]))
        self.assertNotContains(fin_detail, reverse("tenants:inspection", args=[self.tenancy_a.pk]))

        # Caretaker: sees Record Payment & Daily Cash-Up, does NOT see ledger/reports/expenses/owner links
        self.client.force_login(caretaker)
        ct_dash = self.client.get(reverse("dashboard"))
        self.assertContains(ct_dash, f'href="{pay_create_url}"')
        self.assertContains(ct_dash, f'href="{cashup_url}"')
        for url in finance_only_urls + owner_only_urls:
            self.assertNotContains(ct_dash, f'href="{url}"')
        ct_pay = self.client.get(pay_create_url)
        self.assertNotContains(ct_pay, reverse("payments:bulk_create"))

        # Inventory & Lease Agreement: Finance Officer and Supervisor are read-only (no edit forms, 403 on POST)
        inv_url = reverse("tenants:inventory", args=[self.tenancy_a.pk])
        lease_url = reverse("tenants:lease_agreement", args=[self.tenancy_a.pk])
        for ro_user in (self.finance, self.supervisor):
            self.client.force_login(ro_user)
            inv_resp = self.client.get(inv_url)
            self.assertNotContains(inv_resp, 'name="action" value="seed_defaults"')
            self.assertNotContains(inv_resp, 'name="action" value="add_item"')
            self.assertEqual(self.client.post(inv_url, {"action": "seed_defaults"}).status_code, 403)

            lease_resp = self.client.get(lease_url)
            self.assertNotContains(lease_resp, 'name="action" value="update_terms"')
            self.assertNotContains(lease_resp, 'name="action" value="sign"')
            self.assertEqual(self.client.post(lease_url, {"action": "update_terms", "terms_text": "x"}).status_code, 403)

    def test_zero_403_links_rendered_for_every_staff_role(self):
        """Crawl every internal <a href> rendered on Dashboard & Tenant Detail for each role; none may return 403."""
        import re

        caretaker = User.objects.create_user(
            email="caretaker-crawl@p2.test",
            password="Str0ng!Password#2026",
            full_name="Caretaker Crawl",
            role=User.Role.CARETAKER,
        )
        href_re = re.compile(r'href="(/[^"]*)"')
        seed_pages = [reverse("dashboard"), reverse("tenants:detail", args=[self.tenancy_a.pk])]

        for user in (self.owner, self.finance, self.secretary, self.supervisor, caretaker):
            self.client.force_login(user)
            discovered = set()
            for page in seed_pages:
                resp = self.client.get(page)
                self.assertEqual(resp.status_code, 200, f"{user.role} failed to load {page}")
                for href in href_re.findall(resp.content.decode("utf-8")):
                    if href.startswith("/static/") or href.startswith("/media/") or href == "/manifest.webmanifest":
                        continue
                    discovered.add(href)
            for href in sorted(discovered):
                r = self.client.get(href)
                self.assertNotEqual(
                    r.status_code,
                    403,
                    f"Role {user.role} saw link '{href}' in UI but got 403 Forbidden!",
                )

    def test_role_permissions_are_cached_and_avoid_n_plus_one_queries(self):
        """Rendering dashboard for a non-owner must not repeat RolePermissionConfig queries."""
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        self.client.force_login(self.secretary)
        # Warm cache once
        self.assertEqual(self.client.get(reverse("dashboard")).status_code, 200)
        # Subsequent request must execute 0 RolePermissionConfig queries and stay lean
        with CaptureQueriesContext(connection) as ctx:
            resp = self.client.get(reverse("dashboard"))
            self.assertEqual(resp.status_code, 200)
            self.assertContains(resp, 'id="hf-loading-pill"')
        role_cfg_queries = [q["sql"] for q in ctx if "accounts_rolepermissionconfig" in q["sql"].lower()]
        self.assertEqual(len(role_cfg_queries), 0, f"Unexpected repeated RBAC queries: {role_cfg_queries}")
        self.assertLessEqual(len(ctx), 16)

    def test_branded_html_email_and_ui_cleanups(self):
        from django.core import mail
        from apps.notifications.mailer import send_branded_email

        mail.outbox.clear()
        sent = send_branded_email(
            subject="Payment Reminder - Hostel A (Room G1)",
            message=(
                "Hello Patience Appiah,\n\n"
                "Outstanding Balances:\n"
                "- Rent Balance: GH₵ 2,400.00\n"
                "Total Outstanding: GH₵ 2,400.00\n\n"
                "View details: https://dicomflow.vercel.app/portal/login/\n"
            ),
            recipient_list=["resident@example.com"],
        )
        self.assertEqual(sent, 1)
        self.assertEqual(len(mail.outbox), 1)
        msg = mail.outbox[0]
        self.assertEqual(len(msg.alternatives), 1)
        html_body, mime = msg.alternatives[0]
        self.assertEqual(mime, "text/html")
        self.assertIn("HostelFlow", html_body)
        self.assertIn("PAYMENT REMINDER", html_body)
        self.assertIn("Open Tenant Portal", html_body)
        self.assertIn("Rent Balance", html_body)

        # Emails page must not show redundant 'New Email' tab
        self.client.force_login(self.owner)
        emails_resp = self.client.get(reverse("notifications:emails"))
        self.assertEqual(emails_resp.status_code, 200)
        self.assertContains(emails_resp, "Compose Email")
        self.assertNotContains(emails_resp, "New Email")

    def test_site_name_propagates_across_system_and_admins_have_full_access(self):
        from apps.notifications.mailer import render_branded_email_html

        # Any newly created ADMIN automatically gets full Django Admin / superuser access
        new_admin = User.objects.create_user(
            email="newadmin@p2.test",
            password="Str0ng!Password#2026",
            full_name="Second Admin",
            role=User.Role.ADMIN,
        )
        self.assertTrue(new_admin.is_staff)
        self.assertTrue(new_admin.is_superuser)
        self.assertTrue(new_admin.has_perm("payments.delete_payment"))
        self.assertTrue(new_admin.has_module_perms("payments"))

        self.client.force_login(new_admin)
        self.assertEqual(self.client.get(reverse("admin:index")).status_code, 200)

        # Updating site_name via System Branding updates dashboard, manifest, and emails
        resp = self.client.post(
            reverse("hostels:save_site_config"),
            {
                "site_name": "DicomFlow",
                "tagline": "Smart Hostel Ops",
                "currency_symbol": "GH₵",
                "footer_text": "DicomFlow Management",
                "hero_badge": "Smart Hostels",
                "hero_title": "Welcome to DicomFlow",
                "hero_subtitle": "Manage rooms and rent.",
                "maintenance_banner": "Scheduled upgrade tonight",
                "enable_public_registration": "on",
                "enable_tenant_payments": "on",
                "enable_maintenance_tickets": "on",
                "enable_messaging_portal": "on",
            },
        )
        self.assertEqual(resp.status_code, 302)
        dash = self.client.get(reverse("dashboard"))
        self.assertContains(dash, "DicomFlow")
        self.assertContains(dash, "Scheduled upgrade tonight")
        manifest = self.client.get("/manifest.webmanifest")
        self.assertContains(manifest, "DicomFlow")
        email_html = render_branded_email_html("Test Subject", "Hello resident")
        self.assertIn("DicomFlow", email_html)

    def test_staff_email_credentials_and_messaging_portal_responsive(self):
        from django.core import mail

        self.client.force_login(self.owner)
        mail.outbox.clear()

        # Create staff with send_credentials_email=on
        resp = self.client.post(
            reverse("hostels:create_staff"),
            {
                "full_name": "Ama Staff",
                "email": "amastaff@p2.test",
                "password": "Str0ng!Password#2026",
                "role": User.Role.SECRETARY,
                "send_credentials_email": "on",
            },
        )
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ["amastaff@p2.test"])
        self.assertIn("Str0ng!Password#2026", mail.outbox[0].body)
        self.assertEqual(len(mail.outbox[0].alternatives), 1)

        # One-click Auto-Generate & Email Credentials
        staff_user = User.objects.get(email="amastaff@p2.test")
        mail.outbox.clear()
        resp2 = self.client.post(reverse("hostels:email_staff_credentials", args=[staff_user.pk]))
        self.assertEqual(resp2.status_code, 302)
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn("Temporary Password:", mail.outbox[0].body)

        # Messaging portal renders bounded responsive layout
        msg_resp = self.client.get(reverse("notifications:messages"))
        self.assertEqual(msg_resp.status_code, 200)
        self.assertContains(msg_resp, "min-h-0 overflow-hidden")
