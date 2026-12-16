from django.contrib.auth import get_user_model
from django.urls import reverse

from .tests import ShopTestCase


class TableLineTests(ShopTestCase):
    def test_shop_and_admin_pages_have_table_lines(self):
        get_user_model().objects.create_superuser("owner", password="pw12345!")
        self.client.login(username="owner", password="pw12345!")
        self.assertContains(self.client.get(reverse("todays_sales")), "table th, table td")
        self.assertContains(
            self.client.get(reverse("admin:inventory_inventoryitem_changelist")),
            "#result_list th",
        )
