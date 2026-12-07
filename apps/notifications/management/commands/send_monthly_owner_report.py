from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand
from django.db.models import Sum
from django.utils import timezone

from apps.hostels.models import Hostel, Room
from apps.notifications.models import send_tracked_email
from apps.payments.models import Expense, Payment
from apps.tenants.models import RenewalDecision, Tenancy

User = get_user_model()


class Command(BaseCommand):
    help = "Generate and email the Monthly Owner Report (collection rate, occupancy, profit by hostel, renewal/churn)."

    def add_arguments(self, parser):
        parser.add_argument("--dry-run", action="store_true", help="Print report without sending email.")

    def handle(self, *args, **options):
        today = timezone.localdate()
        month_label = today.strftime("%B %Y")
        hostels = list(Hostel.objects.filter(is_active=True).order_by("name"))
        active_tenancies = list(Tenancy.objects.active().select_related("room", "room__hostel").with_financials())
        rooms = list(Room.objects.filter(is_active=True).select_related("hostel").with_occupancy())

        lines = [
            f"HostelFlow Monthly Owner Report - {month_label}",
            "=" * 48,
            "",
        ]
        total_expected = Decimal("0.00")
        total_collected = Decimal("0.00")
        total_expenses = Decimal("0.00")

        for h in hostels:
            h_ten = [t for t in active_tenancies if t.room.hostel_id == h.id]
            h_rooms = [r for r in rooms if r.hostel_id == h.id]
            cap = sum(r.capacity for r in h_rooms)
            occ = sum(r.active_occupants for r in h_rooms)
            occ_pct = round((occ / cap) * 100, 1) if cap > 0 else 0.0
            exp_amt = sum((t.amount_due for t in h_ten), Decimal("0.00"))
            col_amt = sum((t.amount_paid for t in h_ten), Decimal("0.00"))
            h_exp = Expense.objects.filter(hostel=h).aggregate(t=Sum("amount"))["t"] or Decimal("0.00")
            rate = round((col_amt / exp_amt) * 100, 1) if exp_amt > 0 else 0.0
            total_expected += exp_amt
            total_collected += col_amt
            total_expenses += h_exp
            lines.append(
                f"- {h.name}: Occupancy {occ}/{cap} ({occ_pct}%) | Collection {rate}% "
                f"(GHc {col_amt:,.2f} / GHc {exp_amt:,.2f}) | Expenses GHc {h_exp:,.2f} | Net GHc {col_amt - h_exp:,.2f}"
            )

        stay_cnt = RenewalDecision.objects.filter(decision=RenewalDecision.Decision.STAY).count()
        leave_cnt = RenewalDecision.objects.filter(decision=RenewalDecision.Decision.LEAVE).count()
        total_dec = stay_cnt + leave_cnt
        renewal_rate = round((stay_cnt / total_dec) * 100, 1) if total_dec > 0 else 0.0
        churn_rate = round((leave_cnt / total_dec) * 100, 1) if total_dec > 0 else 0.0

        # Avg time-to-first-payment (days from tenancy creation to first non-voided payment)
        first_pay_days = []
        for t in active_tenancies:
            fp = Payment.objects.filter(tenancy=t, is_voided=False).order_by("payment_date").first()
            if fp and t.created_at:
                delta = (fp.payment_date - t.created_at.date()).days
                first_pay_days.append(max(0, delta))
        avg_days_to_pay = round(sum(first_pay_days) / len(first_pay_days), 1) if first_pay_days else 0.0

        overall_rate = round((total_collected / total_expected) * 100, 1) if total_expected > 0 else 0.0
        lines.extend([
            "",
            f"Overall Collection Rate: {overall_rate}% (GHc {total_collected:,.2f} / GHc {total_expected:,.2f})",
            f"Total Expenses: GHc {total_expenses:,.2f} | Net Profit: GHc {total_collected - total_expenses:,.2f}",
            f"Renewal Rate: {renewal_rate}% | Churn Rate: {churn_rate}% (based on {total_dec} decision(s))",
            f"Average Time to First Payment: {avg_days_to_pay} days",
        ])
        body = "\n".join(lines)

        owner_emails = list(
            User.objects.filter(role__in=[User.Role.ADMIN, User.Role.OWNER], is_active=True).values_list("email", flat=True)
        )
        if not options["dry_run"] and owner_emails:
            send_tracked_email(
                subject=f"HostelFlow Monthly Owner Report - {month_label}",
                message=body,
                recipient_list=owner_emails,
            )
        self.stdout.write(self.style.SUCCESS(f"Monthly Owner Report generated ({len(owner_emails)} owner(s))."))
