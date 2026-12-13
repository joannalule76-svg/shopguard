from django.contrib.auth import get_user_model
from django.urls import reverse

from .models import InventoryItem
from .services import confirm_sale
from .tests import ShopTestCase

LONG_NAME = "Toyota Hilux front brake pad set, genuine, 2005 to 2015 models"  # 63 characters


class ItemNameTests(ShopTestCase):
    def setUp(self):
        super().setUp()
        self.owner = get_user_model().objects.create_superuser("owner", password="pw12345!")

    def add_item(self, name):
        self.client.login(username="owner", password="pw12345!")
        return self.client.post(reverse("admin:inventory_inventoryitem_add"), {
            "sku": "LONG1", "name": name, "cost_price": "100", "selling_price": "200",
            "min_price": "150", "stock_quantity": "10", "is_active": "on",
        })

    def test_a_long_item_name_is_saved_in_full(self):
        self.assertGreater(len(LONG_NAME), 20)
        response = self.add_item(LONG_NAME)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(InventoryItem.objects.get(sku="LONG1").name, LONG_NAME)

    def test_a_name_of_exactly_100_characters_is_allowed(self):
        self.assertEqual(self.add_item("x" * 100).status_code, 302)
        self.assertEqual(len(InventoryItem.objects.get(sku="LONG1").name), 100)

    def test_a_name_over_100_characters_is_refused(self):
        response = self.add_item("x" * 101)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(InventoryItem.objects.filter(sku="LONG1").count(), 0)

    def test_a_long_name_shows_in_full_on_the_sales_screens(self):
        item = InventoryItem.objects.create(
            sku="LONG2", name=LONG_NAME, cost_price="100", selling_price="200",
            min_price="150", stock_quantity=10,
        )
        sale = confirm_sale(self.user, [{"item_id": item.pk, "quantity": 1, "price": "200"}], customer_name="Sam")
        self.client.login(username="cashier", password="pw12345!")
        self.assertContains(self.client.get(reverse("todays_sales")), LONG_NAME)
        self.assertContains(self.client.get(reverse("receipt", args=[sale.pk])), LONG_NAME)