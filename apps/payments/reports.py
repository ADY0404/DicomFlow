import json
from calendar import month_abbr, month_name
from decimal import Decimal

from django.contrib.auth.decorators import login_required
from django.db.models import Sum
from django.shortcuts import redirect, render
from django.utils import timezone

from apps.accounts.rbac import capability_required
from apps.hostels.models import Hostel, Room
from apps.payments.models import DepositTransaction, Expense, Payment, PaymentMethod
from apps.tenants.models import RoomInspection, Tenancy


@capability_required("can_manage_finance")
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
    hostels = request.user.accessible_hostels().order_by("name")
    selected_hostel = hostels.filter(pk=hostel_id).first() if hostel_id else None

    pay_qs = Payment.objects.filter(
        is_voided=False,
        payment_date__year=year,
        payment_date__month=month,
        tenancy__room__hostel__in=hostels,
    )
    exp_qs = Expense.objects.filter(
        expense_date__year=year,
        expense_date__month=month,
        hostel__in=hostels,
    )
    dep_qs = DepositTransaction.objects.filter(
        tx_date__year=year,
        tx_date__month=month,
        tenancy__room__hostel__in=hostels,
    )
    insp_qs = RoomInspection.objects.filter(
        is_voided=False,
        damage_charge__gt=0,
        inspected_at__year=year,
        inspected_at__month=month,
        tenancy__room__hostel__in=hostels,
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


@capability_required("can_manage_finance")
def analytics_report_view(request):
    today = timezone.localdate()
    hostel_id = request.GET.get("hostel", "").strip()
    allowed_hostels = request.user.accessible_hostels().order_by("name")
    hostels = list(allowed_hostels)
    selected_hostel = allowed_hostels.filter(pk=hostel_id).first() if hostel_id else None

    tenancies_qs = Tenancy.objects.active().filter(room__hostel__in=allowed_hostels).select_related("room", "room__hostel").with_financials()
    rooms_qs = Room.objects.filter(is_active=True, hostel__in=allowed_hostels).select_related("hostel").with_occupancy()
    pay_qs = Payment.objects.filter(is_voided=False, tenancy__room__hostel__in=allowed_hostels)
    dep_qs = DepositTransaction.objects.filter(tenancy__room__hostel__in=allowed_hostels)
    exp_qs = Expense.objects.filter(hostel__in=allowed_hostels)

    if selected_hostel:
        tenancies_qs = tenancies_qs.filter(room__hostel=selected_hostel)
        rooms_qs = rooms_qs.filter(hostel=selected_hostel)
        pay_qs = pay_qs.filter(tenancy__room__hostel=selected_hostel)
        dep_qs = dep_qs.filter(tenancy__room__hostel=selected_hostel)
        exp_qs = exp_qs.filter(hostel=selected_hostel)

    tenancies = list(tenancies_qs)
    rooms = list(rooms_qs)

    # 6-month trend (3 grouped queries instead of 18 individual queries)
    from datetime import date
    from django.db.models.functions import TruncMonth

    month_keys = []
    for offset in range(5, -1, -1):
        m = today.month - offset
        y = today.year
        while m <= 0:
            m += 12
            y -= 1
        month_keys.append((y, m))

    start_y, start_m = month_keys[0]
    cutoff_date = date(start_y, start_m, 1)

    rent_by_month = {
        (row["m"].year, row["m"].month): row["t"] or Decimal("0.00")
        for row in pay_qs.filter(payment_date__gte=cutoff_date)
        .annotate(m=TruncMonth("payment_date"))
        .values("m")
        .annotate(t=Sum("amount"))
        if row["m"]
    }
    dep_by_month = {
        (row["m"].year, row["m"].month): row["t"] or Decimal("0.00")
        for row in dep_qs.filter(
            tx_type=DepositTransaction.TxType.COLLECTED,
            tx_date__gte=cutoff_date,
        )
        .annotate(m=TruncMonth("tx_date"))
        .values("m")
        .annotate(t=Sum("amount"))
        if row["m"]
    }
    exp_by_month = {
        (row["m"].year, row["m"].month): row["t"] or Decimal("0.00")
        for row in exp_qs.filter(expense_date__gte=cutoff_date)
        .annotate(m=TruncMonth("expense_date"))
        .values("m")
        .annotate(t=Sum("amount"))
        if row["m"]
    }

    months_series = []
    for y, m in month_keys:
        m_rent = rent_by_month.get((y, m), Decimal("0.00"))
        m_dep = dep_by_month.get((y, m), Decimal("0.00"))
        m_exp = exp_by_month.get((y, m), Decimal("0.00"))
        months_series.append({
            "label": f"{month_abbr[m]} {y}",
            "inflow": float(m_rent + m_dep),
            "expenses": float(m_exp),
            "net": float(m_rent + m_dep - m_exp),
        })

    # Expense breakdown by category & top vendors (True P&L)
    cat_labels = dict(Expense.Category.choices)
    expense_cat_rows = [
        {
            "label": cat_labels.get(row["category"], row["category"]),
            "total": row["t"] or Decimal("0.00"),
        }
        for row in exp_qs.values("category").annotate(t=Sum("amount")).order_by("-t")
    ]
    top_vendors = [
        {
            "name": row["vendor_name"],
            "total": row["t"] or Decimal("0.00"),
        }
        for row in exp_qs.exclude(vendor_name="").values("vendor_name").annotate(t=Sum("amount")).order_by("-t")[:6]
    ]

    # Payment method mix
    method_map = {
        row["method"]: row["t"] or Decimal("0.00")
        for row in pay_qs.values("method").annotate(t=Sum("amount"))
    }
    total_method_amt = sum(method_map.values(), Decimal("0.00"))
    method_rows = []
    for code, label in PaymentMethod.choices:
        amt = method_map.get(code, Decimal("0.00"))
        pct = round((amt / total_method_amt) * 100, 1) if total_method_amt > 0 else Decimal("0.0")
        method_rows.append({"label": label, "total": amt, "pct": pct})

    # Receivables summary
    rent_owed = sum((max(Decimal("0.00"), t.balance) for t in tenancies), Decimal("0.00"))
    deposit_owed = sum((max(Decimal("0.00"), t.deposit_balance) for t in tenancies), Decimal("0.00"))
    damage_owed = sum((max(Decimal("0.00"), t.damage_balance_total) for t in tenancies), Decimal("0.00"))
    total_receivables = rent_owed + deposit_owed + damage_owed

    # Hostel occupancy & financial performance table
    target_hostels = [selected_hostel] if selected_hostel else hostels
    hostel_rows = []
    for h in target_hostels:
        h_rooms = [r for r in rooms if r.hostel_id == h.id]
        h_ten = [t for t in tenancies if t.room.hostel_id == h.id]
        cap = sum(r.capacity for r in h_rooms)
        occ = sum(r.active_occupants for r in h_rooms)
        occ_pct = round((occ / cap) * 100, 1) if cap > 0 else 0.0
        billed = sum((t.amount_due + t.deposit_due + t.damage_billed for t in h_ten), Decimal("0.00"))
        collected = sum((t.amount_paid + t.deposit_collected for t in h_ten), Decimal("0.00"))
        owed = sum((max(Decimal("0.00"), t.balance) + max(Decimal("0.00"), t.deposit_balance) + max(Decimal("0.00"), t.damage_balance_total) for t in h_ten), Decimal("0.00"))
        expenses_h = exp_qs.filter(hostel=h).aggregate(t=Sum("amount"))["t"] or Decimal("0.00")
        hostel_rows.append({
            "name": h.name,
            "rooms": len(h_rooms),
            "occupied": occ,
            "capacity": cap,
            "occ_pct": occ_pct,
            "billed": billed,
            "collected": collected,
            "owed": owed,
            "expenses": expenses_h,
            "net": collected - expenses_h,
        })

    total_collected = sum((r["collected"] for r in hostel_rows), Decimal("0.00"))
    total_expenses = sum((r["expenses"] for r in hostel_rows), Decimal("0.00"))
    net_operating_income = total_collected - total_expenses
    profit_margin = round((net_operating_income / total_collected) * 100, 1) if total_collected > 0 else Decimal("0.0")

    # Busiest Hours 7x24 heatmap (Sun..Sat x 00:00..23:00) over last 90 days
    from datetime import timedelta
    from apps.notifications.models import ActivityLog, DirectMessage
    from apps.tenants.models import MaintenanceRequest

    since_90d = timezone.now() - timedelta(days=90)
    day_names = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"]
    grid_counts = [[0] * 24 for _ in range(7)]

    timestamps = list(pay_qs.filter(created_at__gte=since_90d).values_list("created_at", flat=True)[:500])
    timestamps += list(ActivityLog.objects.filter(created_at__gte=since_90d).values_list("created_at", flat=True)[:500])
    timestamps += list(DirectMessage.objects.filter(created_at__gte=since_90d).values_list("created_at", flat=True)[:500])
    maint_qs = MaintenanceRequest.objects.filter(created_at__gte=since_90d)
    if selected_hostel:
        maint_qs = maint_qs.filter(tenancy__room__hostel=selected_hostel)
    timestamps += list(maint_qs.values_list("created_at", flat=True)[:300])

    for ts in timestamps:
        if not ts:
            continue
        local_ts = timezone.localtime(ts)
        # Python weekday(): Mon=0..Sun=6 -> shift so Sun=0..Sat=6
        day_idx = (local_ts.weekday() + 1) % 7
        grid_counts[day_idx][local_ts.hour] += 1

    max_cell = max((max(row) for row in grid_counts), default=0)
    busiest_hours_rows = []
    for d_idx, d_label in enumerate(day_names):
        cells = []
        for hr in range(24):
            cnt = grid_counts[d_idx][hr]
            if cnt == 0 or max_cell == 0:
                level = 0
            else:
                ratio = cnt / max_cell
                level = 4 if ratio >= 0.75 else (3 if ratio >= 0.5 else (2 if ratio >= 0.25 else 1))
            cells.append({
                "hour": f"{hr:02d}:00",
                "count": cnt,
                "level": level,
                "title": f"{d_label} {hr:02d}:00 - {cnt} event" + ("s" if cnt != 1 else ""),
            })
        busiest_hours_rows.append({"day": d_label, "cells": cells})

    return render(
        request,
        "payments/analytics.html",
        {
            "hostels": hostels,
            "selected_hostel": selected_hostel,
            "selected_hostel_id": hostel_id,
            "generated_on": today,
            "months_series": months_series,
            "method_rows": method_rows,
            "method_chart": {
                "labels": [m["label"] for m in method_rows],
                "values": [float(m["total"]) for m in method_rows],
            },
            "rent_owed": rent_owed,
            "deposit_owed": deposit_owed,
            "damage_owed": damage_owed,
            "total_receivables": total_receivables,
            "hostel_rows": hostel_rows,
            "total_collected": total_collected,
            "total_expenses": total_expenses,
            "net_operating_income": net_operating_income,
            "profit_margin": profit_margin,
            "expense_cat_rows": expense_cat_rows,
            "top_vendors": top_vendors,
            "busiest_hours_rows": busiest_hours_rows,
        },
    )
