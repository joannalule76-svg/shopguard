from django.templatetags.static import static

from .models import ShopProfile


def get_shop_branding():
    """Return the saved shop identity, with neutral defaults before setup."""
    profile = ShopProfile.objects.filter(pk=1).first()
    contacts = list(profile.owner_contacts.all()) if profile else []
    primary = next((contact for contact in contacts if contact.is_primary), None)
    if primary is None and contacts:
        primary = contacts[0]

    logo_url = static("inventory/images/shopguard-default.svg")
    if profile and profile.logo:
        logo_url = profile.logo.url

    return {
        "shop_profile": profile,
        "shop_name": profile.shop_name if profile and profile.shop_name else "ShopGuard",
        "shop_phone": primary.phone if primary else "",
        "shop_address": profile.address if profile else "",
        "shop_contacts": contacts,
        "shop_logo_url": logo_url,
        "shop_primary_color": profile.primary_color if profile else "#20231f",
        "shop_accent_color": profile.accent_color if profile else "#c58d3b",
    }
