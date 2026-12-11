from functools import wraps

from django.contrib import messages
from django.shortcuts import redirect

from apps.hostels.models import SiteConfiguration

FEATURE_TOGGLES = [
    # Core toggles
    ("enable_public_registration", "Public Registration", "Allow prospective residents to self-register online.", "Core"),
    ("enable_tenant_payments", "Tenant Online Payments", "Allow residents to pay or submit payment references in the Tenant Portal.", "Core"),
    ("enable_maintenance_tickets", "Maintenance Tickets", "Allow residents and staff to log and track repair requests.", "Core"),
    ("enable_messaging_portal", "Messaging Portal", "In-app direct messaging between residents and staff.", "Core"),
    # Revenue & Collections
    ("enable_payment_links", "One-Tap Payment Links", "Generate signed Paystack/MoMo payment links per debtor with webhook auto-reconciliation.", "Revenue"),
    ("enable_sms_reminders", "Automated SMS Reminders", "Send SMS overdue alerts and receipt notices via Hubtel, Arkesel, or mNotify.", "Revenue"),
    ("enable_deposit_settlement", "Deposit Settlement & Clearance", "One-click move-out settlement netting deposit, damages, and unpaid rent with clearance certificate.", "Revenue"),
    # Operations
    ("enable_floor_plan", "Bed-Slot Visual Floor Plan", "Visual Bed A/B/C room map with gender matching and instant bed or room transfers.", "Operations"),
    ("enable_checkin_qr", "Digital Check-In QR Pass", "Resident QR pass on the Tenant Portal for caretaker check-in and clearance verification.", "Operations"),
    ("enable_asset_tracking", "Bulk Key & Asset Tracking", "Track room keys, padlocks, Wi-Fi vouchers, and furniture issued per resident.", "Operations"),
    # Tenant Experience
    ("enable_pdf_attachments", "PDF Receipt & Lease Attachments", "Attach formatted PDF receipts and leases directly to confirmation emails.", "Tenant Experience"),
    ("enable_room_swaps", "Room-Swap Requests", "Let confirmed residents request room swaps with management approval and automatic rent adjustment.", "Tenant Experience"),
    # Owner Analytics & Engineering
    ("enable_rollover_wizard", "Academic Year Rollover Wizard", "Archive graduated cohorts and roll over approved renewals into the next academic year.", "Analytics & Scale"),
    ("enable_automated_backups", "Automated Backups & Snapshots", "Generate and email full ZIP ledger & resident backup snapshots on demand or via schedule.", "Analytics & Scale"),
    ("enable_portfolio_comparison", "Multi-Branch Portfolio Comparison", "Compare occupancy %, collection rate, maintenance cost per bed, and net yield across hostels.", "Analytics & Scale"),
    # Gate & Front-Desk
    ("enable_visitor_log", "Gate Visitor Log", "Log resident visitors at the gate with live Currently Inside tracking.", "Front Desk & Security"),
    ("enable_parcel_desk", "Parcel & Delivery Desk", "Log packages dropped at the gate, notify residents, and confirm pickup.", "Front Desk & Security"),
    ("enable_incident_log", "Incident & Conduct Log", "Record warnings, curfew breaches, and conduct notes linked to renewal eligibility.", "Front Desk & Security"),
    # Finance Automation
    ("enable_late_fees", "Automated Late-Fee Rules", "Apply configurable per-hostel grace periods and flat or percentage late fees.", "Finance Automation"),
    ("enable_statement_reconcile", "MoMo / Bank CSV Reconcile", "Upload MoMo/Bank CSV statements and auto-match transfers to debtors.", "Finance Automation"),
    ("enable_expense_invoices", "Expense Invoices & Vendors", "Attach invoice photos/PDFs to expenses and view per-vendor spend statements.", "Finance Automation"),
    ("enable_landlord_payouts", "Landlord Payout Statements", "Calculate management commission % and generate monthly owner payout statements.", "Finance Automation"),
    # Maintenance, Polls & Bookings
    ("enable_maintenance_proof", "Maintenance Photo Proof & SLA", "Attach repair completion photos and track average resolution SLA per hostel.", "Engagement & Growth"),
    ("enable_resident_polls", "Resident Pulse Polls", "Run quick 1-click satisfaction polls inside the Tenant Portal.", "Engagement & Growth"),
    ("enable_bed_reservations", "Online Bed Reservations", "Let prospective students hold an open bed online for 48 hours with a hold fee.", "Engagement & Growth"),
]

ALL_FEATURE_FIELDS = [f[0] for f in FEATURE_TOGGLES]


def is_feature_enabled(flag_name: str) -> bool:
    cfg = SiteConfiguration.get_solo()
    return bool(getattr(cfg, flag_name, True))


def feature_required(flag_name: str, fallback_url: str = "dashboard"):
    """Gate a view behind a SiteConfiguration boolean toggle."""

    def decorator(view_func):
        @wraps(view_func)
        def _wrapped(request, *args, **kwargs):
            if not is_feature_enabled(flag_name):
                messages.warning(
                    request,
                    "This feature is currently turned off in Hostel Settings / System Administration.",
                )
                if getattr(request.user, "is_authenticated", False):
                    if getattr(request.user, "is_tenant", False):
                        return redirect("tenants:portal")
                    return redirect(fallback_url)
                return redirect("home")
            return view_func(request, *args, **kwargs)

        return _wrapped

    return decorator
