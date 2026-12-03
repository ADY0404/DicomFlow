from decimal import Decimal

from django import forms
from django.db import models
from django.utils import timezone

from apps.payments.models import PaymentMethod
from apps.tenants.models import Tenancy


class RecordPaymentForm(forms.Form):
    class Category(models.TextChoices):
        RENT = "RENT", "Rent"
        DEPOSIT = "DEPOSIT", "Security Deposit / Caution Fee"
        DAMAGE = "DAMAGE", "Room Inspection / Damage Bill"

    tenancy = forms.ModelChoiceField(
        queryset=Tenancy.objects.active().select_related("room", "room__hostel").order_by("full_name"),
        empty_label="Select tenant...",
    )
    category = forms.ChoiceField(choices=Category.choices, initial=Category.RENT)
    amount = forms.DecimalField(max_digits=10, decimal_places=2, min_value=Decimal("0.01"))
    method = forms.ChoiceField(choices=PaymentMethod.choices, initial=PaymentMethod.MOMO)
    reference_no = forms.CharField(max_length=80, required=False, label="MoMo / Bank Reference (Optional)")
    payment_date = forms.DateField(
        initial=timezone.localdate,
        widget=forms.DateInput(attrs={"type": "date"}),
    )
    notes = forms.CharField(max_length=300, required=False)
