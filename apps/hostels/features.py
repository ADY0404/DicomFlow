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
