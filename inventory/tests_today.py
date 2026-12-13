from datetime import timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.urls import reverse
from django.utils import timezone

from .models import InventoryItem, Payment, Sale
from .services import confirm_sale, record_payment
from .tests import ShopTestCase


class TodaysSalesTests(ShopTestCase):
    def setUp(self):
        super().setUp()
        self.other = get_user_model().objects.create_user("other", password="pw12345!")
        self.url = reverse("todays_sales")

    def login(self, username="cashier"):
        self.client.login(username=username, password="pw12345!")

    def test_page_needs_login(self):
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 302)
        self.assertIn("/login/", response["Location"])

    def test_shows_registered_customer_walk_in_name_and_blank_walk_in(self):
        confirm_sale(self.user, self.basket(2), customer=self.customer, amount_paid=Decimal("500"))
        confirm_sale(self.user, self.basket(1), customer_name="Walk-in Sam")
        confirm_sale(self.user, self.basket(1))
        self.login()
        response = self.client.get(self.url)
        self.assertContains(response, "Mama Joan")
        self.assertContains(response, "Walk-in Sam")
        self.assertContains(response, "<td>Walk-in</td>", html=True)
        self.assertEqual(len(response.context["sale_rows"]), 3)

    def test_only_own_sales_are_shown(self):
        confirm_sale(self.user, self.basket(1), customer_name="Mine")
        confirm_sale(self.other, self.basket(1), customer_name="Not mine")
        self.login()
        response = self.client.get(self.url)
        self.assertContains(response, "Mine")
        self.assertNotContains(response, "Not mine")
        self.assertEqual(len(response.context["sale_rows"]), 1)

    def test_yesterdays_sales_are_not_shown(self):
        sale = confirm_sale(self.user, self.basket(1), customer_name="Old sale")
        Sale.objects.filter(pk=sale.pk).update(timestamp=timezone.now() - timedelta(days=1))
        self.login()
        response = self.client.get(self.url)
        self.assertNotContains(response, "Old sale")
        self.assertEqual(len(response.context["sale_rows"]), 0)

    def test_payments_show_the_customer_name_and_only_own(self):
        confirm_sale(self.user, self.basket(5), customer=self.customer, amount_paid=Decimal("0"))
        record_payment(self.user, self.customer, Decimal("1000"))
        record_payment(self.other, self.customer, Decimal("500"))
        self.login()
        response = self.client.get(self.url)
        rows = response.context["payment_rows"]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["who"], "Mama Joan")
        self.assertEqual(rows[0]["payment"].amount, Decimal("1000"))
        self.assertEqual(rows[0]["owed_now"], Decimal("3500"))

    def test_totals(self):
        confirm_sale(self.user, self.basket(5), customer=self.customer, amount_paid=Decimal("2000"))
        confirm_sale(self.user, self.basket(1))
        record_payment(self.user, self.customer, Decimal("1000"))
        self.login()
        context = self.client.get(self.url).context
        self.assertEqual(context["sales_value"], Decimal("6000"))
        self.assertEqual(context["cash_from_sales"], Decimal("3000"))
        self.assertEqual(context["credit_given"], Decimal("3000"))
        self.assertEqual(context["repayments"], Decimal("1000"))
        self.assertEqual(context["total_cash_in"], Decimal("4000"))

    def test_cost_and_minimum_price_are_never_shown(self):
        secret = InventoryItem.objects.create(
            sku="SKU9", name="Secret item", cost_price="777", selling_price="1000",
            min_price="888", stock_quantity=10,
        )
        basket = [{"item_id": secret.pk, "quantity": 1, "price": "1000"}]
        confirm_sale(self.user, basket)
        self.login()
        response = self.client.get(self.url)
        self.assertContains(response, "Secret item")
        self.assertNotContains(response, "777")
        self.assertNotContains(response, "888")


class ReceiptTests(ShopTestCase):
    def setUp(self):
        super().setUp()
        self.other = get_user_model().objects.create_user("other", password="pw12345!")
        self.owner = get_user_model().objects.create_superuser("owner", password="pw12345!")

    def login(self, username="cashier"):
        self.client.login(username=username, password="pw12345!")

    def url(self, sale):
        return reverse("receipt", args=[sale.pk])

    def test_receipt_needs_login(self):
        sale = confirm_sale(self.user, self.basket(1), customer_name="Walk-in Sam")
        response = self.client.get(self.url(sale))
        self.assertEqual(response.status_code, 302)
        self.assertIn("/login/", response["Location"])

    def test_own_paid_in_full_sale_opens(self):
        sale = confirm_sale(self.user, self.basket(2), customer_name="Walk-in Sam")
        self.login()
        response = self.client.get(self.url(sale))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "RECEIPT")
        self.assertContains(response, "Walk-in Sam")
        self.assertContains(response, "Soap")

    def test_credit_sale_has_no_receipt(self):
        sale = confirm_sale(self.user, self.basket(5), customer=self.customer, amount_paid=Decimal("2000"))
        self.login()
        self.assertEqual(self.client.get(self.url(sale)).status_code, 404)

    def test_shopkeeper_cannot_open_someone_elses_receipt(self):
        sale = confirm_sale(self.other, self.basket(1))
        self.login()
        self.assertEqual(self.client.get(self.url(sale)).status_code, 404)

    def test_shopkeeper_cannot_open_yesterdays_receipt(self):
        sale = confirm_sale(self.user, self.basket(1))
        Sale.objects.filter(pk=sale.pk).update(timestamp=timezone.now() - timedelta(days=1))
        self.login()
        self.assertEqual(self.client.get(self.url(sale)).status_code, 404)

    def test_owner_can_open_any_receipt(self):
        sale = confirm_sale(self.other, self.basket(1))
        Sale.objects.filter(pk=sale.pk).update(timestamp=timezone.now() - timedelta(days=3))
        self.login("owner")
        self.assertEqual(self.client.get(self.url(sale)).status_code, 200)

    def test_receipt_never_shows_cost_or_minimum_price(self):
        secret = InventoryItem.objects.create(
            sku="SKU9", name="Secret item", cost_price="777", selling_price="1000",
            min_price="888", stock_quantity=10,
        )
        sale = confirm_sale(self.user, [{"item_id": secret.pk, "quantity": 1, "price": "1000"}])
        self.login()
        response = self.client.get(self.url(sale))
        self.assertContains(response, "Secret item")
        self.assertNotContains(response, "777")
        self.assertNotContains(response, "888")

    def test_todays_sales_buttons(self):
        paid = confirm_sale(self.user, self.basket(1), customer_name="Cash Sam")
        credit = confirm_sale(self.user, self.basket(5), customer=self.customer, amount_paid=Decimal("2000"))
        self.login()
        response = self.client.get(reverse("todays_sales"))
        self.assertContains(response, reverse("receipt", args=[paid.pk]))
        self.assertContains(response, reverse("invoice", args=[credit.pk]))
        self.assertNotContains(response, reverse("receipt", args=[credit.pk]))
        self.assertNotContains(response, reverse("invoice", args=[paid.pk]))


class PaymentReceiptTests(ShopTestCase):
    def setUp(self):
        super().setUp()
        self.other = get_user_model().objects.create_user("other", password="pw12345!")
        self.owner = get_user_model().objects.create_superuser("owner", password="pw12345!")
        confirm_sale(self.user, self.basket(5), customer=self.customer, amount_paid=Decimal("0"))  # owes 5000
        self.payment = record_payment(self.user, self.customer, Decimal("1500"))

    def login(self, username="cashier"):
        self.client.login(username=username, password="pw12345!")

    def url(self):
        return reverse("payment_receipt", args=[self.payment.pk])

    def test_needs_login(self):
        response = self.client.get(self.url())
        self.assertEqual(response.status_code, 302)
        self.assertIn("/login/", response["Location"])

    def test_own_payment_opens_and_shows_amount_and_balance(self):
        self.login()
        response = self.client.get(self.url())
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "PAYMENT RECEIPT")
        self.assertContains(response, "Mama Joan")
        self.assertContains(response, "1500")
        self.assertEqual(response.context["owed_now"], Decimal("3500"))

    def test_shopkeeper_cannot_open_someone_elses_payment(self):
        self.login("other")
        self.assertEqual(self.client.get(self.url()).status_code, 404)

    def test_shopkeeper_cannot_open_yesterdays_payment(self):
        Payment.objects.filter(pk=self.payment.pk).update(timestamp=timezone.now() - timedelta(days=1))
        self.login()
        self.assertEqual(self.client.get(self.url()).status_code, 404)

    def test_owner_can_open_any_payment_receipt(self):
        Payment.objects.filter(pk=self.payment.pk).update(timestamp=timezone.now() - timedelta(days=5))
        self.login("owner")
        self.assertEqual(self.client.get(self.url()).status_code, 200)

    def test_missing_payment_is_not_found(self):
        self.login()
        self.assertEqual(self.client.get(reverse("payment_receipt", args=[99999])).status_code, 404)

    def test_never_shows_cost_or_minimum_price(self):
        secret = InventoryItem.objects.create(
            sku="SKU9", name="Secret item", cost_price="777", selling_price="1000",
            min_price="888", stock_quantity=10,
        )
        basket = [{"item_id": secret.pk, "quantity": 2, "price": "1000"}]
        confirm_sale(self.user, basket, customer=self.customer, amount_paid=Decimal("0"))
        self.login()
        response = self.client.get(self.url())
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "777")
        self.assertNotContains(response, "888")

    def test_todays_sales_has_a_button_for_each_payment(self):
        self.login()
        response = self.client.get(reverse("todays_sales"))
        self.assertContains(response, self.url())