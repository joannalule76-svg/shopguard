from datetime import timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.urls import reverse
from django.utils import timezone

from .models import DailyBalance, InventoryItem, Sale, SaleLine, SaleReversal
from .services import confirm_sale
from .tests import ShopTestCase


class DailyBalanceItemsTests(ShopTestCase):
    def setUp(self):
        super().setUp()
        self.owner = get_user_model().objects.create_superuser("owner", password="pw12345!")
        self.sugar = InventoryItem.objects.create(
            sku="SKU2", name="Sugar", cost_price="777", selling_price="2000",
            min_price="1500", stock_quantity=30,
        )

    def sugar_basket(self, quantity=1):
        return [{"item_id": self.sugar.pk, "quantity": quantity, "price": "2000"}]

    def page(self, book=None):
        book = book or DailyBalance.objects.get(date=timezone.localdate())
        self.client.login(username="owner", password="pw12345!")
        return self.client.get(reverse("admin:inventory_dailybalance_change", args=[book.pk]))

    def test_items_are_grouped_with_quantity_and_value(self):
        confirm_sale(self.user, self.basket(2), customer_name="Sam")   # 2 soap = 2000
        confirm_sale(self.user, self.basket(3), customer_name="Ann")   # 3 soap = 3000
        confirm_sale(self.user, self.sugar_basket(1))                  # 1 sugar = 2000
        html = self.page().content.decode()
        summary = html[html.index("Items sold, grouped"):html.index("Every sale, line by line")]
        self.assertIn("Soap", summary)
        self.assertIn("Sugar", summary)
        self.assertIn(">5<", summary)        # 2 + 3 soap
        self.assertIn(">5000.00<", summary)  # soap value
        self.assertIn(">6<", summary)        # total units: 5 soap + 1 sugar
        self.assertIn(">7000.00<", summary)  # total value

    def test_every_sale_line_is_listed_with_who_and_how(self):
        confirm_sale(self.user, self.basket(2), customer=self.customer, amount_paid=Decimal("500"))
        confirm_sale(self.user, self.basket(1), customer_name="Walk-in Sam")
        confirm_sale(self.user, self.basket(1))
        response = self.page()
        self.assertContains(response, "Mama Joan")
        self.assertContains(response, "Walk-in Sam")
        self.assertContains(response, "cashier")
        self.assertContains(response, "Walk-in")
        self.assertContains(response, "#1")

    def test_only_that_days_sales_are_shown(self):
        old = confirm_sale(self.user, self.sugar_basket(1), customer_name="Old")
        yesterday = timezone.now() - timedelta(days=1)
        Sale.objects.filter(pk=old.pk).update(timestamp=yesterday)
        confirm_sale(self.user, self.basket(1), customer_name="Today")
        book_yesterday = DailyBalance.objects.create(date=timezone.localdate() - timedelta(days=1))
        today_html = self.page().content.decode()
        self.assertIn("Soap", today_html)
        self.assertNotIn("Sugar", today_html)
        yesterday_html = self.page(book_yesterday).content.decode()
        self.assertIn("Sugar", yesterday_html)
        self.assertNotIn("Soap", yesterday_html)

    def test_a_day_with_no_sales_says_so(self):
        quiet = DailyBalance.objects.create(date=timezone.localdate() - timedelta(days=3))
        response = self.page(quiet)
        self.assertContains(response, "Nothing was sold on this day.")
        self.assertContains(response, "No sales on this day.")

    def test_reversed_lines_are_flagged_and_left_out_of_the_totals(self):
        confirm_sale(self.user, self.basket(2), customer_name="Keep")
        gone = confirm_sale(self.user, self.sugar_basket(4), customer_name="Undone")
        line = SaleLine.objects.get(sale=gone)
        SaleReversal.objects.create(
            sale_line=line, reversed_by=self.owner, reason="Customer returned",
            status=SaleReversal.ACCEPTED,
        )
        html = self.page().content.decode()
        summary = html[html.index("Items sold, grouped"):html.index("Every sale, line by line")]
        self.assertNotIn("Sugar", summary)
        self.assertIn("Soap", summary)
        detail = html[html.index("Every sale, line by line"):]
        self.assertIn("Sugar", detail)
        self.assertIn("REVERSED", detail)

    def test_item_names_are_escaped(self):
        tricky = InventoryItem.objects.create(
            sku="SKU3", name="<b>x</b>", cost_price="10", selling_price="100",
            min_price="50", stock_quantity=5,
        )
        confirm_sale(self.user, [{"item_id": tricky.pk, "quantity": 1, "price": "100"}])
        response = self.page()
        self.assertContains(response, "&lt;b&gt;x&lt;/b&gt;")
        self.assertNotContains(response, "<b>x</b>")

    def test_cost_price_is_not_shown(self):
        confirm_sale(self.user, self.sugar_basket(1))
        self.assertNotContains(self.page(), "777")

    def test_shopkeeper_cannot_open_the_daily_balance_page(self):
        confirm_sale(self.user, self.basket(1))
        book = DailyBalance.objects.get(date=timezone.localdate())
        self.client.login(username="cashier", password="pw12345!")
        response = self.client.get(reverse("admin:inventory_dailybalance_change", args=[book.pk]))
        self.assertEqual(response.status_code, 302)