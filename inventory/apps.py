from django.apps import AppConfig


class InventoryConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "inventory"

    def ready(self):
        from django.contrib import admin

        admin.site.site_header = "ShopGuard Owner Panel"
        admin.site.site_title = "ShopGuard"
        admin.site.index_title = "Shop management"
