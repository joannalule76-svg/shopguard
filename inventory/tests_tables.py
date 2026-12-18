from pathlib import Path

from django.contrib.auth import get_user_model
from django.contrib.staticfiles import finders
from django.urls import reverse

from .tests import ShopTestCase


def read_css(name):
    return Path(finders.find(f"inventory/css/{name}")).read_text(encoding="utf-8")


class TableLineTests(ShopTestCase):
    def test_shop_and_admin_pages_have_table_lines(self):
        get_user_model().objects.create_superuser("owner", password="pw12345!")
        self.client.login(username="owner", password="pw12345!")

        # The table-line rules now live in shared CSS files...
        self.assertIn("table th, table td", read_css("shopguard.css"))
        self.assertIn("#result_list th", read_css("admin.css"))

        # ...and the pages must actually load those files.
        self.assertContains(
            self.client.get(reverse("todays_sales")), "inventory/css/shopguard.css"
        )
        self.assertContains(
            self.client.get(reverse("admin:inventory_inventoryitem_changelist")),
            "inventory/css/admin.css",
        )
