from django.conf import settings
from django.contrib import admin
from django.urls import path, include
from django.views.static import serve


def serve_media(request, path):
    """Show uploaded files (the shop logo). The app runs on one shop computer, so
    Django can serve these itself, even with DEBUG off."""
    return serve(request, path, document_root=settings.MEDIA_ROOT)


urlpatterns = [
    path("admin/", admin.site.urls),
    path("media/<path:path>", serve_media),
    path("", include("inventory.urls")),
]
