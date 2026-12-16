from decimal import Decimal

from django.contrib.auth import get_user_model
from django.urls import reverse

from .models import InventoryItem, SaleLine
from .services import accept_sale_reversal, confirm_sale, request_sale_reversal
from .tests import ShopTestCase


class OwnerReportTests(ShopTestCase):
    def setUp(self):
        super().setUp()
        self.owner = get_user_model().objects.create_superuser("owner", password="pw12345!")

    def login(self, name="owner"):
        self.client.login(username=name, password="pw12345!")

    def test_shopkeeper_is_refused(self):
        self.login("cashier")
        for name in ("profit_report", "stock_check"):
            self.assertEqual(self.client.get(reverse(name)).status_code, 403)

    def test_profit_and_bargaining(self):
        confirm_sale(self.user, self.basket(2, price="900"))
        line = SaleLine.objects.get()
        self.login()
        context = self.client.get(reverse("profit_report")).context
        self.assertEqual(context["sales_total"], Decimal("1800"))
        self.assertEqual(context["profit_total"], Decimal("1800") - line.unit_cost_price * 2)
        self.assertEqual(context["discount_total"], (line.unit_price_listed - 900) * 2)

    def test_reversed_items_are_left_out(self):
        confirm_sale(self.user, self.basket(2))
        reversal = request_sale_reversal(self.user, SaleLine.objects.get().pk, "Returned")
        accept_sale_reversal(self.owner, reversal.pk)
        self.login()
        self.assertEqual(self.client.get(reverse("profit_report")).context["sales_total"], 0)

    def test_impossible_date_does_not_crash(self):
        self.login()
        response = self.client.get(reverse("profit_report") + "?start=2026-02-31")
        self.assertEqual(response.status_code, 200)

    def test_stock_check_finds_missing_and_changes_nothing(self):
        item_id = self.basket(1)[0]["item_id"]
        item = InventoryItem.objects.get(pk=item_id)
        start = item.stock_quantity
        self.login()
        context = self.client.post(
            reverse("stock_check"), {f"count-{item.pk}": str(start - 3)}
        ).context
        self.assertEqual(context["missing"], 3)
        self.assertEqual(context["missing_value"], item.cost_price * 3)
        item.refresh_from_db()
        self.assertEqual(item.stock_quantity, start)

    def test_admin_buttons(self):
        self.login()
        response = self.client.get(reverse("admin:inventory_dailybalance_changelist"))
        self.assertContains(response, reverse("profit_report"))
        self.assertContains(response, reverse("stock_check"))
