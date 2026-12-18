from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.shortcuts import redirect, render

from .models import ShopProfile
from .shop_settings_forms import OwnerContactFormSet, ShopProfileForm


@login_required
def shop_settings(request):
    """Let only the shop owner edit this installation's identity."""
    if not request.user.is_superuser:
        raise PermissionDenied

    profile, _ = ShopProfile.objects.get_or_create(
        pk=1,
        defaults={"shop_name": ""},
    )

    if request.method == "POST":
        form = ShopProfileForm(request.POST, request.FILES, instance=profile)
        contacts = OwnerContactFormSet(
            request.POST,
            request.FILES,
            instance=profile,
        )
        if form.is_valid() and contacts.is_valid():
            form.save()
            contacts.save()
            messages.success(request, "Shop settings saved.")
            return redirect("shop_settings")
    else:
        form = ShopProfileForm(instance=profile)
        contacts = OwnerContactFormSet(instance=profile)

    return render(
        request,
        "inventory/shop_settings.html",
        {"form": form, "contacts": contacts},
    )
