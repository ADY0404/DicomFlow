from django import forms
from django.core.exceptions import ValidationError

from apps.hostels.models import Hostel, Room
from apps.tenants.models import Tenancy, normalize_ghana_phone, normalize_name


class TenantRegistrationForm(forms.Form):
    hostel = forms.ModelChoiceField(
        queryset=Hostel.objects.filter(is_active=True),
        empty_label="Select your hostel",
    )
    floor = forms.ChoiceField(
        choices=[("", "Select floor"), *Room.Floor.choices],
        required=False,
    )
    room = forms.ModelChoiceField(
        queryset=Room.objects.filter(is_active=True),
        empty_label="Select your room",
    )
    full_name = forms.CharField(max_length=150)
    profile_picture = forms.ImageField(required=False, label="Profile Picture (Optional)")
    phone = forms.CharField(max_length=20, label="Phone Number (Ghana)")
    email = forms.EmailField(required=True, label="Email Address (Required for Tenant Portal login & receipts)")
    guardian_contact = forms.CharField(max_length=150, label="Guardian / Emergency Contact")
    id_type = forms.ChoiceField(choices=Tenancy.IDType.choices, initial=Tenancy.IDType.GHANA_CARD)
    id_number = forms.CharField(max_length=60, label="ID Number")

    def clean_phone(self):
        return normalize_ghana_phone(self.cleaned_data["phone"])

    def clean(self):
        cleaned = super().clean()
        hostel = cleaned.get("hostel")
        floor = cleaned.get("floor") or None
        room = cleaned.get("room")
        full_name = cleaned.get("full_name")

        if hostel and hostel.has_multiple_floors and not floor:
            self.add_error("floor", "Please select your floor (Ground or First).")

        if room and hostel and room.hostel_id != hostel.id:
            self.add_error("room", "Selected room does not belong to the chosen hostel.")

        if room and hostel and hostel.has_multiple_floors and floor and room.floor != floor:
            self.add_error("room", "Selected room does not match the chosen floor.")

        if room and full_name:
            norm = normalize_name(full_name)
            if Tenancy.objects.filter(
                room=room,
                normalized_name=norm,
                status=Tenancy.Status.ACTIVE,
            ).exists():
                raise ValidationError(
                    "An active registration with this name already exists in this room. "
                    "Please contact hostel management if you need to update your details."
                )

        return cleaned
