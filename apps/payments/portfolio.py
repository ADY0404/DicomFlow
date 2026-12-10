"""Multi-Branch / Academic-Year Portfolio Comparison Analytics."""

from decimal import Decimal

from django.contrib.auth.decorators import login_required
from django.db.models import Sum
from django.shortcuts import render

from apps.accounts.rbac import capability_required
from apps.hostels.features import feature_required
from apps.hostels.models import Room
from apps.payments.models import Expense
from apps.tenants.models import MaintenanceRequest, Tenancy


@login_required
@capability_required("can_manage_finance")
@feature_required("enable_portfolio_comparison")
def portfolio_comparison_view(request):
    """Compare occupancy %, collection rate, maintenance cost per bed, and net yield across branches & academic years."""
    hostels = list(request.user.accessible_hostels())
    selected_year = (request.GET.get("year") or "").strip()

    available_years = list(
        Tenancy.objects.filter(room__hostel__in=hostels)
        .exclude(academic_year="")
        .values_list("academic_year", flat=True)
        .distinct()
        .order_by("-academic_year")
    )

    branch_rows = []
    for h in hostels:
        rooms = list(Room.objects.filter(hostel=h, is_active=True))
        total_beds = sum(r.capacity for r in rooms)
        ten_qs = Tenancy.objects.with_financials().filter(room__hostel=h)
        if selected_year:
            ten_qs = ten_qs.filter(academic_year=selected_year)
        else:
            ten_qs = ten_qs.filter(status=Tenancy.Status.ACTIVE)

        tenancies = list(ten_qs)
        occupied = len(tenancies)
        occ_pct = round((occupied / total_beds) * 100, 1) if total_beds else 0.0
        billed = sum((t.amount_due for t in tenancies), Decimal("0.00"))
        collected = sum((t.amount_paid for t in tenancies), Decimal("0.00"))
        owed = sum((max(Decimal("0.00"), t.balance) for t in tenancies), Decimal("0.00"))
        collection_rate = round((float(collected) / float(billed)) * 100, 1) if billed > 0 else 0.0

        expenses = Expense.objects.filter(hostel=h).aggregate(s=Sum("amount"))["s"] or Decimal("0.00")
        maint_cost = (
            MaintenanceRequest.objects.filter(tenancy__room__hostel=h).aggregate(s=Sum("repair_cost"))["s"]
            or Decimal("0.00")
        )
        net_yield = collected - expenses
        maint_per_bed = (maint_cost / total_beds).quantize(Decimal("0.01")) if total_beds else Decimal("0.00")
        yield_per_bed = (net_yield / total_beds).quantize(Decimal("0.01")) if total_beds else Decimal("0.00")

        branch_rows.append(
            {
                "hostel": h,
                "rooms": len(rooms),
                "total_beds": total_beds,
                "occupied": occupied,
                "occ_pct": occ_pct,
                "billed": billed,
                "collected": collected,
                "owed": owed,
                "collection_rate": collection_rate,
                "expenses": expenses,
                "maint_cost": maint_cost,
                "maint_per_bed": maint_per_bed,
                "net_yield": net_yield,
                "yield_per_bed": yield_per_bed,
            }
        )

    # Academic-year trend summary
    year_rows = []
    for yr in available_years:
        t_list = list(Tenancy.objects.with_financials().filter(room__hostel__in=hostels, academic_year=yr))
        billed_y = sum((t.amount_due for t in t_list), Decimal("0.00"))
        coll_y = sum((t.amount_paid for t in t_list), Decimal("0.00"))
        rate_y = round((float(coll_y) / float(billed_y)) * 100, 1) if billed_y > 0 else 0.0
        year_rows.append(
            {
                "year": yr,
                "residents": len(t_list),
                "billed": billed_y,
                "collected": coll_y,
                "rate": rate_y,
            }
        )

    return render(
        request,
        "payments/portfolio.html",
        {
            "branch_rows": branch_rows,
            "year_rows": year_rows,
            "available_years": available_years,
            "selected_year": selected_year,
        },
    )
