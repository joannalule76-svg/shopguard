from django import forms
from django.forms import inlineformset_factory

from .models import OwnerContact, ShopProfile


class ShopProfileForm(forms.ModelForm):
    class Meta:
        model = ShopProfile
        fields = ["shop_name", "address", "logo", "primary_color", "accent_color"]
        widgets = {
            "shop_name": forms.TextInput(attrs={"placeholder": "Shop name"}),
            "address": forms.TextInput(attrs={"placeholder": "Shop address"}),
            "logo": forms.ClearableFileInput(attrs={"accept": ".png,.jpg,.jpeg,.webp"}),
            "primary_color": forms.TextInput(attrs={"type": "color"}),
            "accent_color": forms.TextInput(attrs={"type": "color"}),
        }


class OwnerContactForm(forms.ModelForm):
    class Meta:
        model = OwnerContact
        fields = ["name", "phone", "email", "is_primary"]
        widgets = {
            "name": forms.TextInput(attrs={"placeholder": "Contact name"}),
            "phone": forms.TextInput(attrs={"placeholder": "Phone number"}),
            "email": forms.EmailInput(attrs={"placeholder": "Optional email"}),
        }


OwnerContactFormSet = inlineformset_factory(
    ShopProfile,
    OwnerContact,
    form=OwnerContactForm,
    extra=2,
    can_delete=True,
)
