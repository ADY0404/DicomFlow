import html
import re
from django.conf import settings
from django.core.mail import send_mail as django_send_mail

URL_RE = re.compile(r"https?://[^\s<>\"']+")
KV_LINE_RE = re.compile(r"^(?:[-*]\s+)?([A-Za-z0-9 /()#.&-]{2,36}):\s+(.+)$")


def _get_brand_name() -> str:
    try:
        from apps.hostels.models import SiteConfiguration

        name = (SiteConfiguration.get_solo().site_name or "").strip()
        if name:
            return name
    except Exception:
        pass
    return "HostelFlow"


def _infer_category(subject: str, brand_name: str = "HostelFlow") -> tuple[str, str]:
    """Return (badge_label, accent_hex) based on the email subject."""
    s = (subject or "").lower()
    if any(k in s for k in ("reminder", "overdue", "balance", "arrears")):
        return "PAYMENT REMINDER", "#B45309"
    if any(k in s for k in ("receipt", "payment received", "payment confirmed", "credited")):
        return "OFFICIAL RECEIPT", "#047857"
    if any(k in s for k in ("password", "login", "welcome", "confirmed", "credentials", "portal")):
        return "PORTAL ACCESS", "#0F766E"
    if any(k in s for k in ("notice", "announcement")):
        return "HOSTEL NOTICE", "#0F766E"
    if any(k in s for k in ("maintenance", "repair", "ticket")):
        return "MAINTENANCE UPDATE", "#0369A1"
    if any(k in s for k in ("renewal", "lease", "move-out")):
        return "LEASE & RENEWAL", "#0F766E"
    return f"{brand_name.upper()} UPDATE", "#0F766E"


def _infer_cta_label(url: str, subject: str, brand_name: str = "HostelFlow") -> str:
    u = (url or "").lower()
    s = (subject or "").lower()
    if "/portal" in u:
        return "Open Tenant Portal"
    if "/receipt" in u:
        return "View Official Receipt"
    if "/announcements" in u:
        return "View Notice Board"
    if "/maintenance" in u:
        return "View Maintenance Ticket"
    if "reminder" in s or "balance" in s:
        return "View Balance & Pay Online"
    return f"Open in {brand_name}"


def _linkify_escaped(text: str) -> str:
    escaped = html.escape(text)
    return URL_RE.sub(
        lambda m: (
            f'<a href="{m.group(0)}" style="color:#0F766E;font-weight:600;text-decoration:underline;word-break:break-all;">'
            f"{m.group(0)}</a>"
        ),
        escaped,
    )


def render_branded_email_html(
    subject: str,
    message: str,
    *,
    category: str | None = None,
    cta_url: str | None = None,
    cta_label: str | None = None,
) -> str:
    """Render a crisp, mobile-friendly branded HTML email from plain-text content."""
    brand_name = _get_brand_name()
    safe_brand = html.escape(brand_name)
    badge_label, accent = _infer_category(subject, brand_name)
    if category:
        badge_label = category.upper()

    # Auto-detect first URL for the primary CTA button if not explicitly passed
    detected_url = cta_url
    if not detected_url:
        m = URL_RE.search(message or "")
        if m:
            detected_url = m.group(0).rstrip(".,);")
    button_label = cta_label or (_infer_cta_label(detected_url, subject, brand_name) if detected_url else "")

    blocks = [b.strip() for b in re.split(r"\n\s*\n", (message or "").strip()) if b.strip()]
    body_parts: list[str] = []

    for block in blocks:
        lines = [ln.strip() for ln in block.splitlines() if ln.strip()]
        kv_rows: list[tuple[str, str]] = []
        intro_lines: list[str] = []

        for ln in lines:
            # Skip standalone URL-only lines if we're rendering a CTA button for it
            if detected_url and ln == detected_url:
                continue
            kv = KV_LINE_RE.match(ln)
            if kv and not ln.lower().startswith(("http:", "https:")):
                key, val = kv.group(1).strip(), kv.group(2).strip()
                # If value is just the CTA URL, treat as regular text
                if URL_RE.fullmatch(val):
                    intro_lines.append(ln)
                else:
                    kv_rows.append((key, val))
            elif ln.startswith(("- ", "* ")) and not kv_rows:
                kv_rows.append(("", ln[2:].strip()))
            else:
                intro_lines.append(ln)

        if intro_lines:
            p_html = "<br>".join(_linkify_escaped(ln) for ln in intro_lines)
            body_parts.append(
                f'<p style="margin:0 0 14px 0;font-size:15px;line-height:1.6;color:#334155;">{p_html}</p>'
            )

        if kv_rows:
            rows_html = []
            for idx, (k, v) in enumerate(kv_rows):
                border = "border-top:1px solid #E2E8F0;" if idx > 0 else ""
                is_highlight = any(
                    w in k.lower() for w in ("total", "outstanding", "balance", "password", "amount")
                )
                val_color = "#0F172A" if not is_highlight else accent
                if k:
                    rows_html.append(
                        f'<tr>'
                        f'<td style="padding:10px 14px;{border}font-size:13px;color:#64748B;font-weight:600;">{html.escape(k)}</td>'
                        f'<td align="right" style="padding:10px 14px;{border}font-size:14px;color:{val_color};font-weight:700;font-variant-numeric:tabular-nums;">{_linkify_escaped(v)}</td>'
                        f'</tr>'
                    )
                else:
                    rows_html.append(
                        f'<tr>'
                        f'<td colspan="2" style="padding:9px 14px;{border}font-size:14px;color:#1E293B;">&#8226;&nbsp;{_linkify_escaped(v)}</td>'
                        f'</tr>'
                    )
            body_parts.append(
                '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" '
                'style="margin:6px 0 18px 0;background-color:#F8FAFC;border:1px solid #E2E8F0;border-radius:8px;border-collapse:separate;">'
                + "".join(rows_html)
                + "</table>"
            )

    cta_html = ""
    if detected_url:
        safe_url = html.escape(detected_url, quote=True)
        cta_html = (
            '<table role="presentation" cellpadding="0" cellspacing="0" style="margin:20px 0 16px 0;">'
            '<tr>'
            f'<td style="background-color:#0F766E;border-radius:6px;">'
            f'<a href="{safe_url}" target="_blank" '
            'style="display:inline-block;padding:12px 22px;font-size:14px;font-weight:700;color:#FFFFFF;text-decoration:none;letter-spacing:0.01em;">'
            f"{html.escape(button_label)} &rarr;</a>"
            "</td>"
            "</tr>"
            "</table>"
        )

    safe_subject = html.escape(subject or f"{brand_name} Notification")
    safe_badge = html.escape(badge_label)

    return (
        "<!doctype html>"
        '<html lang="en">'
        "<head>"
        '<meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1.0">'
        f"<title>{safe_subject}</title>"
        "</head>"
        '<body style="margin:0;padding:0;background-color:#F1F5F9;font-family:-apple-system,BlinkMacSystemFont,\'Segoe UI\',Roboto,Helvetica,Arial,sans-serif;color:#0F172A;">'
        '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background-color:#F1F5F9;padding:24px 12px;">'
        "<tr>"
        '<td align="center">'
        '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="max-width:580px;background-color:#FFFFFF;border:1px solid #E2E8F0;border-radius:10px;overflow:hidden;">'
        # Header banner
        '<tr>'
        '<td style="background-color:#0F172A;padding:20px 24px;border-bottom:3px solid #0F766E;">'
        '<table role="presentation" width="100%" cellpadding="0" cellspacing="0">'
        "<tr>"
        f'<td style="font-size:18px;font-weight:800;color:#FFFFFF;letter-spacing:-0.02em;">{safe_brand}</td>'
        f'<td align="right"><span style="display:inline-block;padding:4px 10px;border-radius:4px;background-color:{accent};color:#FFFFFF;font-size:10px;font-weight:700;letter-spacing:0.08em;">{safe_badge}</span></td>'
        "</tr>"
        "</table>"
        "</td>"
        "</tr>"
        # Title & Body
        '<tr>'
        '<td style="padding:26px 24px 20px 24px;">'
        f'<h1 style="margin:0 0 18px 0;font-size:20px;line-height:1.3;font-weight:800;color:#0F172A;">{safe_subject}</h1>'
        + "".join(body_parts)
        + cta_html
        + "</td>"
        "</tr>"
        # Footer
        '<tr>'
        '<td style="background-color:#F8FAFC;border-top:1px solid #E2E8F0;padding:16px 24px;">'
        '<p style="margin:0;font-size:12px;line-height:1.5;color:#64748B;">'
        f'<strong style="color:#334155;">{safe_brand} Management System</strong><br>'
        "This is an automated message from your hostel management team. Do not share private login credentials with anyone."
        "</p>"
        "</td>"
        "</tr>"
        "</table>"
        "</td>"
        "</tr>"
        "</table>"
        "</body>"
        "</html>"
    )


def send_branded_email(
    subject: str,
    message: str,
    from_email: str | None = None,
    recipient_list: list[str] | None = None,
    *,
    fail_silently: bool = False,
    category: str | None = None,
    cta_url: str | None = None,
    cta_label: str | None = None,
    attachments: list[tuple[str, bytes, str]] | None = None,
    **kwargs,
) -> int:
    """Drop-in replacement for django.core.mail.send_mail that attaches branded HTML and optional PDF/file attachments."""
    from django.core.mail import EmailMultiAlternatives

    recipients = [r for r in (recipient_list or []) if r]
    if not recipients:
        return 0
    html_body = kwargs.pop("html_message", None) or render_branded_email_html(
        subject,
        message,
        category=category,
        cta_url=cta_url,
        cta_label=cta_label,
    )
    if attachments:
        msg = EmailMultiAlternatives(
            subject=subject,
            body=message,
            from_email=from_email or settings.DEFAULT_FROM_EMAIL,
            to=recipients,
        )
        msg.attach_alternative(html_body, "text/html")
        for fname, content, mimetype in attachments:
            msg.attach(fname, content, mimetype)
        return msg.send(fail_silently=fail_silently)

    return django_send_mail(
        subject=subject,
        message=message,
        from_email=from_email or settings.DEFAULT_FROM_EMAIL,
        recipient_list=recipients,
        fail_silently=fail_silently,
        html_message=html_body,
        **kwargs,
    )
