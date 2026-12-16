from django.conf import settings


def shop_brand(request):
    """Expose the configured shop identity to all templates."""
    return {
        "shop_name": getattr(settings, "SHOP_NAME", "ShopGuard"),
        "shop_phone": getattr(settings, "SHOP_PHONE", ""),
    }
