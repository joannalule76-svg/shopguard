from .branding import get_shop_branding


def shop_brand(request):
    """Expose the saved shop identity to all app and admin templates."""
    return get_shop_branding()
