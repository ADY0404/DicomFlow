from datetime import date, timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.hostels.models import Hostel, Room
from apps.notifications.models import MessageDeliveryLog
from apps.payments.models import Expense, FinanceAuditLog, Payment, PaymentMethod
from apps.tenants.models import RoomInspection, Tenancy

User = get_user_model()


class Phase3And4Tests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_superuser(
            email="owner@p34.test",
            username="p34owner",
            password="OwnerStrongPassword!99",
            full_name="P34 Owner",
        )
        self.finance = User.objects.create_user(
            email="finance@p34.test",
            username="p34finance",
            password="StaffStrongPassword!99",
            full_name="P34 Finance",
            role=User.Role.FINANCE_OFFICER,
        )
        self.secretary = User.objects.create_user(
            email="secretary@p34.test",
            username="p34secretary",
            password="StaffStrongPassword!99",
            full_name="P34 Secretary",
            role=User.Role.SECRETARY,
        )
        self.caretaker = User.objects.create_user(
            email="caretaker@p34.test",
            username="p34caretaker",
            password="StaffStrongPassword!99",
            full_name="P34 Caretaker",
            role=User.Role.CARETAKER,
        )
        self.tenant = User.objects.create_user(
            email="tenant@p34.test",
            username="p34tenant",
            password="TenantStrongPassword!99",
            full_name="P34 Tenant",
            role=User.Role.TENANT,
        )

        self.hostel_a = Hostel.objects.create(name="North Wing", has_multiple_floors=False)
        self.hostel_b = Hostel.objects.create(name="South Wing", has_multiple_floors=False)
        self.room_a1 = Room.objects.create(
            hostel=self.hostel_a, floor=None, room_number="N1", capacity=2, rent_per_person=Decimal("1000.00")
        )
        self.room_a2_full = Room.objects.create(
            hostel=self.hostel_a, floor=None, room_number="N2", capacity=1, rent_per_person=Decimal("1000.00")
        )
        self.room_b1 = Room.objects.create(
            hostel=self.hostel_b, floor=None, room_number="S1", capacity=2, rent_per_person=Decimal("1200.00")
        )
        self.tenancy_a = Tenancy.objects.create(
            user=self.tenant,
            room=self.room_a1,
            full_name="Kwesi Boateng",
            phone_e164="+233241234567",
            email="kwesi@p34.test",
            guardian_contact="0201234567",
            id_type=Tenancy.IDType.GHANA_CARD,
            id_number="GHA-340000001-1",
            start_date=date(2026, 1, 1),
            end_date=timezone.localdate() - timedelta(days=45),
            amount_due=Decimal("1000.00"),
            is_confirmed=True,
        )
        self.tenancy_b = Tenancy.objects.create(
            room=self.room_b1,
            full_name="Esi Mensah",
            phone_e164="+233249876543",
            email="esi@p34.test",
            guardian_contact="0209876543",
            id_type=Tenancy.IDType.GHANA_CARD,
            id_number="GHA-340000002-2",
            start_date=date(2026, 1, 1),
            end_date=timezone.localdate() + timedelta(days=60),
            amount_due=Decimal("1200.00"),
            is_confirmed=True,
        )

    def test_sequential_receipt_numbers_are_gap_free(self):
        year = timezone.localdate().year
        p1 = Payment.objects.create(
            tenancy=self.tenancy_a, amount=Decimal("200.00"), method=PaymentMethod.MOMO, received_by=self.owner
        )
        p2 = Payment.objects.create(
            tenancy=self.tenancy_b, amount=Decimal("300.00"), method=PaymentMethod.CASH, received_by=self.owner
        )
        self.assertEqual(p1.receipt_number, f"RCP-{year}-00001")
        self.assertEqual(p2.receipt_number, f"RCP-{year}-00002")

    def test_finance_audit_log_and_owner_only_screen(self):
        self.client.force_login(self.finance)
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(
                reverse("payments:create"),
                {
                    "tenancy": str(self.tenancy_a.pk),
                    "category": "RENT",
                    "amount": "250.00",
                    "method": PaymentMethod.MOMO,
                    "reference_no": "AUD-123",
                    "payment_date": str(timezone.localdate()),
                },
            )
        payment = Payment.objects.get(tenancy=self.tenancy_a)
        self.assertTrue(
            FinanceAuditLog.objects.filter(
                action=FinanceAuditLog.Action.PAYMENT_RECORDED, reference=payment.receipt_number
            ).exists()
        )
        # Delivery log recorded the receipt email
        self.assertTrue(
            MessageDeliveryLog.objects.filter(
                channel=MessageDeliveryLog.Channel.EMAIL,
                recipient__icontains="kwesi@p34.test",
                status=MessageDeliveryLog.Status.SENT,
            ).exists()
        )

        # Void payment records PAYMENT_VOIDED audit entry
        self.client.post(reverse("payments:void", args=[payment.pk]), {"void_reason": "Duplicate entry"})
        self.assertTrue(
            FinanceAuditLog.objects.filter(
                action=FinanceAuditLog.Action.PAYMENT_VOIDED, reference=payment.receipt_number
            ).exists()
        )

        # Expense delete records EXPENSE_DELETED audit entry before deleting
        exp = Expense.objects.create(
            hostel=self.hostel_a, description="Bulb", amount=Decimal("50.00"), recorded_by=self.owner
        )
        self.client.post(reverse("payments:delete_expense", args=[exp.pk]))
        self.assertTrue(
            FinanceAuditLog.objects.filter(
                action=FinanceAuditLog.Action.EXPENSE_DELETED, amount=Decimal("50.00")
            ).exists()
        )

        # Only Owner can view /audit-log/
        for user in (self.finance, self.secretary, self.tenant):
            self.client.force_login(user)
            self.assertEqual(self.client.get(reverse("payments:audit_log")).status_code, 403)

        self.client.force_login(self.owner)
        audit_resp = self.client.get(reverse("payments:audit_log"))
        self.assertEqual(audit_resp.status_code, 200)
        self.assertContains(audit_resp, "Finance Audit Log")
        self.assertContains(audit_resp, payment.receipt_number)

    def test_weekly_auto_archive_respects_unpaid_damage_and_deposit(self):
        # Pay rent in full, but leave an unpaid damage charge on an old lease (>30d past end_date)
        Payment.objects.create(
            tenancy=self.tenancy_a, amount=Decimal("1000.00"), method=PaymentMethod.CASH, received_by=self.owner
        )
        RoomInspection.objects.create(
            tenancy=self.tenancy_a,
            inspection_type=RoomInspection.InspectionType.CHECK_OUT,
            damage_charge=Decimal("150.00"),
            damage_paid=Decimal("0.00"),
            inspected_by=self.owner,
        )
        call_command("run_weekly_maintenance", "--force")
        self.tenancy_a.refresh_from_db()
        self.assertEqual(self.tenancy_a.status, Tenancy.Status.ACTIVE)

    def test_caretaker_role_and_room_transfer_capacity_check(self):
        self.assertIn((User.Role.CARETAKER, "Caretaker"), User.PRIMARY_ROLES)
        # Caretaker can record on-site payments, but cannot export financial reports or view expenses
        self.client.force_login(self.caretaker)
        self.assertEqual(self.client.get(reverse("payments:create")).status_code, 200)
        self.assertEqual(self.client.get(reverse("payments:expenses")).status_code, 403)
        self.assertEqual(self.client.get(reverse("payments:export", args=["payments", "csv"])).status_code, 403)

        # Fill room_a2_full (capacity 1)
        Tenancy.objects.create(
            room=self.room_a2_full,
            full_name="Room Filler",
            phone_e164="+233240000001",
            email="filler@p34.test",
            guardian_contact="0200000001",
            id_type=Tenancy.IDType.GHANA_CARD,
            id_number="GHA-340000009-9",
            is_confirmed=True,
        )
        self.client.force_login(self.owner)
        self.client.post(
            reverse("tenants:transfer", args=[self.tenancy_a.pk]),
            {"room": str(self.room_a2_full.pk)},
        )
        self.tenancy_a.refresh_from_db()
        self.assertEqual(self.tenancy_a.room_id, self.room_a1.pk)

    def test_global_search_is_staff_only_hostel_scoped_and_role_filtered(self):
        p = Payment.objects.create(
            tenancy=self.tenancy_a, amount=Decimal("100.00"), method=PaymentMethod.MOMO, received_by=self.owner
        )

        # Tenant blocked
        self.client.force_login(self.tenant)
        self.assertEqual(self.client.get(reverse("global_search"), {"q": "Kwesi"}).status_code, 403)

        # Secretary sees tenant but NOT payment receipts
        self.client.force_login(self.secretary)
        sec_resp = self.client.get(reverse("global_search"), {"q": p.receipt_number})
        self.assertEqual(sec_resp.status_code, 200)
        self.assertEqual(sec_resp.json()["results"], [])

        # Finance scoped to North Wing sees Kwesi & receipt, NOT Esi (South Wing)
        self.finance.assigned_hostels.add(self.hostel_a)
        self.client.force_login(self.finance)
        fin_resp = self.client.get(reverse("global_search"), {"q": p.receipt_number})
        self.assertEqual(len(fin_resp.json()["results"]), 1)
        self.assertEqual(fin_resp.json()["results"][0]["type"], "Receipt")

        esi_resp = self.client.get(reverse("global_search"), {"q": "Mensah"})
        self.assertEqual(esi_resp.json()["results"], [])

    def test_dashboard_arrears_ageing_and_payment_search(self):
        p = Payment.objects.create(
            tenancy=self.tenancy_a, amount=Decimal("100.00"), method=PaymentMethod.MOMO, received_by=self.owner
        )
        self.client.force_login(self.owner)

        # Dashboard renders Arrears Ageing (tenancy_a is 45 days overdue -> 31 to 60 Days Overdue)
        dash = self.client.get(reverse("dashboard"))
        self.assertContains(dash, "Arrears Ageing")
        self.assertContains(dash, "31 to 60 Days Overdue")

        # Payments ledger search filters by receipt number
        search_resp = self.client.get(reverse("payments:list"), {"q": p.receipt_number})
        self.assertContains(search_resp, p.receipt_number)
        self.assertNotContains(search_resp, "Esi Mensah")
