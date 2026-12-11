"""Pure-Python zero-dependency PDF generator for HostelFlow receipts, leases, and clearance certificates."""

from decimal import Decimal
from django.utils import timezone


def _pdf_escape(text: str) -> str:
    clean = (text or "").replace("GH₵", "GHS ").replace("—", "-").replace("·", "-")
    clean = "".join(ch if 32 <= ord(ch) <= 126 else " " for ch in clean)
    return clean.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def _build_simple_pdf(title: str, subtitle: str, rows: list[tuple[str, str]], footer: str = "") -> bytes:
    """Build a valid single-page A4 PDF document with clean typography and tabular rows."""
    ops: list[str] = []
    # Top brand header bar (deep teal #0F766E)
    ops.append("0.059 0.463 0.431 rg 0 770 595 72 re f")
    ops.append("1 1 1 rg BT /F2 18 Tf 42 812 Td (" + _pdf_escape(title) + ") Tj ET")
    ops.append("0.82 0.96 0.94 rg BT /F1 10 Tf 42 792 Td (" + _pdf_escape(subtitle) + ") Tj ET")

    # Hairline content box
    y = 735
    ops.append("0.06 0.09 0.16 rg")
    for label, value in rows:
        if label == "---":
            ops.append(f"0.88 0.91 0.94 RG 0.8 w 42 {y + 6} m 553 {y + 6} l S")
            y -= 16
            continue
        if not value:
            ops.append(f"0.06 0.09 0.16 rg BT /F2 11 Tf 42 {y} Td ({_pdf_escape(label)}) Tj ET")
            y -= 20
            continue
        ops.append(f"0.39 0.45 0.55 rg BT /F1 10 Tf 42 {y} Td ({_pdf_escape(label)}) Tj ET")
        ops.append(f"0.06 0.09 0.16 rg BT /F2 10 Tf 210 {y} Td ({_pdf_escape(value)}) Tj ET")
        ops.append(f"0.93 0.95 0.97 RG 0.5 w 42 {y - 7} m 553 {y - 7} l S")
        y -= 24
        if y < 90:
            break

    if footer:
        ops.append("0.45 0.51 0.59 rg BT /F1 9 Tf 42 46 Td (" + _pdf_escape(footer) + ") Tj ET")

    stream = "\n".join(ops).encode("latin-1", errors="replace")

    objs: list[bytes] = [
        b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n",
        b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n",
        (
            b"3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] "
            b"/Resources << /Font << /F1 4 0 R /F2 5 0 R >> >> /Contents 6 0 R >>\nendobj\n"
        ),
        b"4 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\nendobj\n",
        b"5 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold >>\nendobj\n",
        f"6 0 obj\n<< /Length {len(stream)} >>\nstream\n".encode("ascii") + stream + b"\nendstream\nendobj\n",
    ]

    out = bytearray(b"%PDF-1.4\n")
    offsets: list[int] = [0]
    for obj in objs:
        offsets.append(len(out))
        out.extend(obj)
    xref_pos = len(out)
    out.extend(f"xref\n0 {len(objs) + 1}\n".encode("ascii"))
    out.extend(b"0000000000 65535 f \n")
    for off in offsets[1:]:
        out.extend(f"{off:010d} 00000 n \n".encode("ascii"))
    out.extend(
        (
            f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\n"
            f"startxref\n{xref_pos}\n%%EOF\n"
        ).encode("ascii")
    )
    return bytes(out)


def generate_receipt_pdf(payment, remaining_balance: Decimal, brand_name: str = "HostelFlow") -> bytes:
    tenancy = payment.tenancy
    rows = [
        ("OFFICIAL PAYMENT RECEIPT", ""),
        ("Receipt Number", str(payment.receipt_number)),
        ("Payment Date", payment.payment_date.strftime("%d %b %Y")),
        ("Resident Name", tenancy.full_name),
        ("Hostel & Room", f"{tenancy.room.hostel.name} - Room {tenancy.room.room_number}"),
        ("Payment Method", payment.get_method_display()),
        ("Reference", payment.reference_no or "-"),
        ("---", ""),
        ("Amount Paid", f"GHS {payment.amount:,.2f}"),
        ("Remaining Rent Balance", f"GHS {max(Decimal('0.00'), remaining_balance):,.2f}"),
        ("Received By", getattr(payment.received_by, "full_name", "Management")),
    ]
    return _build_simple_pdf(
        title=f"{brand_name} - Official Receipt",
        subtitle=f"Receipt #{payment.receipt_number} | Generated {timezone.now():%d %b %Y %H:%M}",
        rows=rows,
        footer=f"{brand_name} Hostel Management System - Verified Electronic Receipt",
    )


def generate_clearance_pdf(tenancy, summary: dict, brand_name: str = "HostelFlow") -> bytes:
    rows = [
        ("MOVE-OUT DEPOSIT SETTLEMENT & CLEARANCE CERTIFICATE", ""),
        ("Resident Name", tenancy.full_name),
        ("Hostel & Room", f"{tenancy.room.hostel.name} - Room {tenancy.room.room_number}"),
        ("Phone / Email", f"{tenancy.phone_e164} | {tenancy.email or '-'}"),
        ("Academic Year", tenancy.academic_year or "-"),
        ("---", ""),
        ("Security Deposit Held", f"GHS {summary['deposit_held']:,.2f}"),
        ("Unpaid Rent Deducted", f"GHS {summary['unpaid_rent']:,.2f}"),
        ("Inspection / Damage Charges", f"GHS {summary['damage_owed']:,.2f}"),
        ("Unreturned Assets Count", str(summary.get("unreturned_assets", 0))),
        ("---", ""),
        ("Net Refund Due to Resident", f"GHS {summary['net_refund_due']:,.2f}"),
        ("Net Balance Still Owed", f"GHS {summary['net_balance_owed']:,.2f}"),
        ("Settlement Status", summary.get("status_label", "Cleared")),
    ]
    return _build_simple_pdf(
        title=f"{brand_name} - Move-Out Clearance",
        subtitle=f"Issued {timezone.now():%d %b %Y %H:%M}",
        rows=rows,
        footer=f"{brand_name} - Official Deposit Settlement & Move-Out Clearance",
    )


def generate_tenant_data_pdf(user, tenancies: list, brand_name: str = "HostelFlow") -> bytes:
    """Generate a clean human-readable PDF personal record & payment statement for a tenant."""
    rows: list[tuple[str, str]] = [
        ("RESIDENT ACCOUNT SUMMARY", ""),
        ("Full Name", user.full_name or "-"),
        ("Email Address", user.email or "-"),
        ("Phone Number", user.phone_e164 or "-"),
        ("Exported On", timezone.now().strftime("%d %b %Y, %H:%M")),
    ]
    for t in tenancies:
        rows.append(("---", ""))
        rows.append((f"TENANCY: {t.room.hostel.name} - ROOM {t.room.room_number}", ""))
        rows.append(("Status / Academic Year", f"{t.get_status_display()} | {t.academic_year or '-'}"))
        rows.append(("Lease Dates", f"{t.start_date or 'Pending'} to {t.end_date or 'Pending'}"))
        rows.append(("Rent Due", f"GHS {t.amount_due:,.2f}"))
        paid_payments = [p for p in t.payments.all() if not p.is_voided]
        total_paid = sum((p.amount for p in paid_payments), Decimal("0.00"))
        rows.append(("Total Rent Paid", f"GHS {total_paid:,.2f} ({len(paid_payments)} receipt(s))"))
        rows.append(("Rent Balance", f"GHS {max(Decimal('0.00'), t.amount_due - total_paid):,.2f}"))
        for p in paid_payments[:6]:
            rows.append((f"  Receipt {p.receipt_number}", f"GHS {p.amount:,.2f} via {p.method} ({p.payment_date:%d %b %Y})"))
    return _build_simple_pdf(
        title=f"{brand_name} - My Resident Record",
        subtitle=f"Personal Data & Payment Statement for {user.full_name}",
        rows=rows,
        footer=f"{brand_name} - Self-Service Resident Data Export",
    )
