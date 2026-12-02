from calendar import month_name
from decimal import Decimal

from django.contrib.auth.decorators import login_required
from django.db.models import Sum
from django.shortcuts import render
from django.utils import timezone

from apps.hostels.models import Hostel
from apps.payments.models import DepositTransaction, Expense, Payment, PaymentMethod
from apps.tenants.models import RoomInspection


@login_required
def monthly_statement_view(request):
    today = timezone.localdate()
    try:
        year = int(request.GET.get("year", today.year))
        month = int(request.GET.get("month", today.month))
        if not (1 <= month <= 12):
            month = today.month
    except ValueError:
        year, month = today.year, today.month

    hostel_id = request.GET.get("hostel", "")
    hostels = Hostel.objects.filter(is_active=True).order_by("name")
    selected_hostel = Hostel.objects.filter(pk=hostel_id).first() if hostel_id else None

    pay_qs = Payment.objects.filter(
        is_voided=False,
        payment_date__year=year,
        payment_date__month=month,
    )
    exp_qs = Expense.objects.filter(
        expense_date__year=year,
        expense_date__month=month,
    )
    dep_qs = DepositTransaction.objects.filter(
        tx_date__year=year,
        tx_date__month=month,
    )
    insp_qs = RoomInspection.objects.filter(
        is_voided=False,
        damage_charge__gt=0,
        inspected_at__year=year,
        inspected_at__month=month,
    )

    if selected_hostel:
        pay_qs = pay_qs.filter(tenancy__room__hostel=selected_hostel)
        exp_qs = exp_qs.filter(hostel=selected_hostel)
        dep_qs = dep_qs.filter(tenancy__room__hostel=selected_hostel)
        insp_qs = insp_qs.filter(tenancy__room__hostel=selected_hostel)

    method_totals = {
        row["method"]: row["total"] or Decimal("0.00")
        for row in pay_qs.values("method").annotate(total=Sum("amount"))
    }
    income_by_method = [
        {"code": code, "label": label, "total": method_totals.get(code, Decimal("0.00"))}
        for code, label in PaymentMethod.choices
    ]
    total_income = sum((item["total"] for item in income_by_method), Decimal("0.00"))

    cat_totals = {
        row["category"]: row["total"] or Decimal("0.00")
        for row in exp_qs.values("category").annotate(total=Sum("amount"))
    }
    expenses_by_category = [
        {"code": code, "label": label, "total": cat_totals.get(code, Decimal("0.00"))}
        for code, label in Expense.Category.choices
    ]
    total_expenses = sum((item["total"] for item in expenses_by_category), Decimal("0.00"))

    dep_totals = {
        row["tx_type"]: row["total"] or Decimal("0.00")
        for row in dep_qs.values("tx_type").annotate(total=Sum("amount"))
    }
    deposits_collected = dep_totals.get(DepositTransaction.TxType.COLLECTED, Decimal("0.00"))
    deposits_refunded = dep_totals.get(DepositTransaction.TxType.REFUNDED, Decimal("0.00"))
    deposits_retained = dep_totals.get(DepositTransaction.TxType.RETAINED, Decimal("0.00"))

    insp_agg = insp_qs.aggregate(billed=Sum("damage_charge"), paid=Sum("damage_paid"))
    inspection_billed = insp_agg["billed"] or Decimal("0.00")
    inspection_paid = insp_agg["paid"] or Decimal("0.00")
    inspection_owed = max(Decimal("0.00"), inspection_billed - inspection_paid)
    retained_for_insp = (
        dep_qs.filter(tx_type=DepositTransaction.TxType.RETAINED, inspection__isnull=False)
        .aggregate(total=Sum("amount"))["total"]
        or Decimal("0.00")
    )
    inspection_direct_paid = max(Decimal("0.00"), inspection_paid - retained_for_insp)

    total_cash_inflow = total_income + deposits_collected + inspection_direct_paid
    net_cash_flow = total_cash_inflow - deposits_refunded - total_expenses
    net_profit = total_income + inspection_paid - total_expenses

    return render(
        request,
        "payments/monthly_statement.html",
        {
            "year": year,
            "month": month,
            "month_label": f"{month_name[month]} {year}",
            "months": [(i, month_name[i]) for i in range(1, 13)],
            "years": list(range(today.year - 2, today.year + 2)),
            "hostels": hostels,
            "selected_hostel": selected_hostel,
            "selected_hostel_id": hostel_id,
            "income_by_method": income_by_method,
            "total_income": total_income,
            "expenses_by_category": expenses_by_category,
            "total_expenses": total_expenses,
            "deposits_collected": deposits_collected,
            "deposits_refunded": deposits_refunded,
            "deposits_retained": deposits_retained,
            "inspection_billed": inspection_billed,
            "inspection_paid": inspection_paid,
            "inspection_owed": inspection_owed,
            "total_cash_inflow": total_cash_inflow,
            "net_cash_flow": net_cash_flow,
            "net_profit": net_profit,
            "payment_count": pay_qs.count(),
            "expense_count": exp_qs.count(),
        },
    )
