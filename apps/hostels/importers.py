from datetime import date, datetime
from decimal import Decimal
from io import BytesIO

import openpyxl
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import Http404, HttpResponse, HttpResponseForbidden
from django.shortcuts import redirect, render

from apps.hostels.models import Hostel, Room
from apps.tenants.models import Tenancy, normalize_ghana_phone, normalize_name


def _parse_date(val, default_date):
    if isinstance(val, datetime):
        return val.date()
    if isinstance(val, date):
        return val
    if val:
        s = str(val).strip()
        for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%m/%d/%Y", "%d-%m-%Y"):
            try:
                return datetime.strptime(s, fmt).date()
            except ValueError:
                continue
    return default_date


def _parse_floor(raw, hostel: Hostel):
    if not hostel.has_multiple_floors:
        return None
    s = str(raw or "").strip().lower()
    if "first" in s or s == "f" or s == "1":
        return Room.Floor.FIRST
    return Room.Floor.GROUND


@login_required
def download_import_template_view(request, kind: str):
    if not request.user.is_owner:
        return HttpResponseForbidden("Only Owners can download import templates.")

    wb = openpyxl.Workbook()
    ws = wb.active

    if kind == "rooms":
        ws.title = "Rooms"
        ws.append(["Hostel", "Floor", "Room No.", "Capacity", "Rent per Person (GHS)"])
        ws.append(["Hostel A", "Ground", "G10", 2, 2400])
        ws.append(["Hostel A", "First", "F10", 4, 1800])
        ws.append(["Hostel B", "", "B10", 2, 2200])
        filename = "hostelflow_rooms_template.xlsx"
    elif kind == "residents":
        ws.title = "Residents"
        ws.append([
            "Hostel",
            "Room No.",
            "Full Name",
            "Phone",
            "Email",
            "Guardian Contact",
            "ID Type",
            "ID Number",
            "Start Date",
            "End Date",
            "Amount Due (Optional)",
        ])
        ws.append([
            "Hostel A",
            "G1",
            "Kwame Mensah",
            "0241234567",
            "kwame@example.com",
            "Kofi Mensah 0209998888",
            "Ghana Card",
            "GHA-123456789-0",
            "2026-09-01",
            "2027-06-30",
            "",
        ])
        filename = "hostelflow_residents_template.xlsx"
    else:
        raise Http404("Unknown template type.")

    buf = BytesIO()
    wb.save(buf)
    buf.seek(0)
    resp = HttpResponse(
        buf.getvalue(),
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
    resp["Content-Disposition"] = f'attachment; filename="{filename}"'
    return resp


@login_required
def import_excel_view(request):
    if not request.user.is_owner:
        return HttpResponseForbidden("Only Owners can import Excel files.")

    report = None

    if request.method == "POST":
        import_type = request.POST.get("import_type", "")
        upload = request.FILES.get("excel_file")

        if not upload or not upload.name.lower().endswith(".xlsx"):
            messages.error(request, "Please upload a valid .xlsx Excel file.")
            return redirect("hostels:import_excel")

        if upload.size > 5 * 1024 * 1024:
            messages.error(request, "Excel file is too large (maximum 5 MB).")
            return redirect("hostels:import_excel")

        try:
            wb = openpyxl.load_workbook(upload, data_only=True, read_only=True)
            ws = wb.active
            rows = []
            for idx, row in enumerate(ws.iter_rows(values_only=True)):
                if idx > 1001:
                    wb.close()
                    messages.error(request, "Workbook exceeds the maximum of 1,000 data rows per import.")
                    return redirect("hostels:import_excel")
                rows.append(row)
            wb.close()
        except Exception as exc:
            messages.error(request, f"Could not read Excel file: {exc}")
            return redirect("hostels:import_excel")

        if len(rows) < 2:
            messages.warning(request, "The uploaded workbook has no data rows below the header.")
            return redirect("hostels:import_excel")

        created = 0
        skipped = 0
        errors = []

        if import_type == "rooms":
            for idx, row in enumerate(rows[1:], start=2):
                if not row or not any(row):
                    continue
                hostel_name = str(row[0] or "").strip()
                floor_raw = row[1] if len(row) > 1 else ""
                room_no = str(row[2] or "").strip() if len(row) > 2 else ""
                cap_raw = row[3] if len(row) > 3 else 1
                rent_raw = row[4] if len(row) > 4 else 0

                if not hostel_name or not room_no:
                    errors.append(f"Row {idx}: Missing Hostel or Room No.")
                    continue

                hostel = Hostel.objects.filter(name__iexact=hostel_name).first()
                if not hostel:
                    has_floors = bool(str(floor_raw or "").strip())
                    hostel = Hostel.objects.create(
                        name=hostel_name,
                        has_multiple_floors=has_floors,
                        enable_deposits=True,
                    )

                try:
                    capacity = max(1, int(cap_raw or 1))
                    rent = Decimal(str(rent_raw or "0").replace(",", "").strip())
                except Exception:
                    errors.append(f"Row {idx}: Invalid capacity or rent value.")
                    continue

                if Room.objects.filter(hostel=hostel, room_number__iexact=room_no).exists():
                    skipped += 1
                    continue

                Room.objects.create(
                    hostel=hostel,
                    floor=_parse_floor(floor_raw, hostel),
                    room_number=room_no,
                    capacity=capacity,
                    rent_per_person=rent,
                )
                created += 1

            report = {"type": "Rooms", "created": created, "skipped": skipped, "errors": errors}
            messages.success(request, f"Imported {created} room(s) ({skipped} skipped).")

        elif import_type == "residents":
            id_map = {
                "ghana card": Tenancy.IDType.GHANA_CARD,
                "student id": Tenancy.IDType.STUDENT_ID,
                "passport": Tenancy.IDType.PASSPORT,
                "voter id": Tenancy.IDType.VOTER_ID,
            }
            today = date.today()
            default_end = date(today.year + 1, today.month, min(today.day, 28))

            for idx, row in enumerate(rows[1:], start=2):
                if not row or not any(row):
                    continue
                hostel_name = str(row[0] or "").strip()
                room_no = str(row[1] or "").strip() if len(row) > 1 else ""
                full_name = str(row[2] or "").strip() if len(row) > 2 else ""
                phone_raw = str(row[3] or "").strip() if len(row) > 3 else ""
                email = str(row[4] or "").strip() if len(row) > 4 else ""
                guardian = str(row[5] or "Not provided").strip() if len(row) > 5 else "Not provided"
                id_type_raw = str(row[6] or "").strip().lower() if len(row) > 6 else ""
                id_number = str(row[7] or "Pending").strip() if len(row) > 7 else "Pending"
                start_raw = row[8] if len(row) > 8 else None
                end_raw = row[9] if len(row) > 9 else None
                amt_raw = row[10] if len(row) > 10 else None

                if not hostel_name or not room_no or not full_name:
                    errors.append(f"Row {idx}: Hostel, Room No., and Full Name are required.")
                    continue

                room = Room.objects.select_related("hostel").filter(
                    hostel__name__iexact=hostel_name,
                    room_number__iexact=room_no,
                ).first()
                if not room:
                    errors.append(f"Row {idx}: Room '{room_no}' not found in '{hostel_name}'. Import rooms first.")
                    continue

                if Tenancy.objects.filter(
                    room=room,
                    normalized_name=normalize_name(full_name),
                    status=Tenancy.Status.ACTIVE,
                ).exists():
                    skipped += 1
                    continue

                try:
                    phone_e164 = normalize_ghana_phone(phone_raw) if phone_raw else "+233000000000"
                except Exception:
                    errors.append(f"Row {idx}: Invalid phone '{phone_raw}' for {full_name}.")
                    continue

                start_date = _parse_date(start_raw, today)
                end_date = _parse_date(end_raw, default_end)
                if end_date < start_date:
                    end_date = start_date

                amount_due = room.rent_per_person
                is_custom = False
                if amt_raw not in (None, ""):
                    try:
                        amount_due = Decimal(str(amt_raw).replace(",", "").strip())
                        is_custom = amount_due != room.rent_per_person
                    except Exception:
                        pass

                Tenancy.objects.create(
                    room=room,
                    full_name=full_name,
                    phone_e164=phone_e164,
                    email=email,
                    guardian_contact=guardian or "Not provided",
                    id_type=id_map.get(id_type_raw, Tenancy.IDType.GHANA_CARD),
                    id_number=id_number or "Pending",
                    start_date=start_date,
                    end_date=end_date,
                    amount_due=amount_due,
                    is_custom_rent=is_custom,
                )
                created += 1

            report = {"type": "Residents", "created": created, "skipped": skipped, "errors": errors}
            messages.success(request, f"Imported {created} resident(s) ({skipped} skipped).")

    return render(request, "hostels/import_excel.html", {"report": report})
