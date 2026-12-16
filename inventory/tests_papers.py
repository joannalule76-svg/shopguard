from datetime import timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.urls import reverse
from django.utils import timezone

from .models import InventoryItem, Quotation, Sale, SaleLine
from .services import accept_sale_reversal, confirm_sale, request_sale_reversal
from .tests import ShopTestCase


class PaperTests(ShopTestCase):
    def setUp(self):
        super().setUp()
        self.owner = get_user_model().objects.create_superuser("owner", password="pw12345!")
        self.other = get_user_model().objects.create_user("other", password="pw12345!")
        self.client.login(username="cashier", password="pw12345!")

    def combined(self, *sales):
        query = "&".join(f"sale={sale.pk}" for sale in sales)
        return self.client.get(reverse("combined_receipt") + "?" + query, follow=True)

    def test_pro_forma_changes_no_stock_or_cash_and_keeps_basket(self):
        item_id = self.basket(1)[0]["item_id"]
        stock = InventoryItem.objects.get(pk=item_id).stock_quantity
        session = self.client.session
        session["basket"] = self.basket(2)
        session.save()
        response = self.client.post(
            reverse("sales_entry"), {"action": ["confirm", "quote"]}, follow=True
        )
        self.assertContains(response, "NOT A RECEIPT")
        self.assertEqual(Quotation.objects.get().total_amount, Decimal("2000"))
        self.assertEqual(Sale.objects.count(), 0)
        self.assertEqual(InventoryItem.objects.get(pk=item_id).stock_quantity, stock)
        self.assertEqual(len(self.client.session["basket"]), 1)

        self.client.login(username="owner", password="pw12345!")
        page = reverse("admin:inventory_quotation_change", args=[Quotation.objects.get().pk])
        self.assertEqual(self.client.get(page).status_code, 200)

    def test_combined_receipt_totals_and_returns(self):
        first = confirm_sale(self.user, self.basket(2), customer_name="Sam")
        second = confirm_sale(self.user, self.basket(1), customer_name="Sam")
        line = SaleLine.objects.get(sale=second)
        reversal = request_sale_reversal(self.user, line.pk, "Returned")
        accept_sale_reversal(self.owner, reversal.pk)
        response = self.combined(first, second)
        self.assertContains(response, "COMBINED RECEIPT")
        self.assertEqual(response.context["total"], Decimal("3000"))
        self.assertEqual(response.context["net_total"], Decimal("2000"))
        self.assertEqual(response.context["paid"], Decimal("2000"))
        self.assertContains(self.client.get(reverse("receipt", args=[second.pk])), "RETURNED")

    def test_combined_receipt_rules(self):
        walk_in = confirm_sale(self.user, self.basket(1))
        registered = confirm_sale(self.user, self.basket(1), customer=self.customer)
        theirs = confirm_sale(self.other, self.basket(1))
        self.assertContains(self.combined(walk_in, registered), "one customer")
        self.assertEqual(self.combined(walk_in, theirs).status_code, 404)
        self.assertContains(self.client.get(reverse("combined_receipt"), follow=True), "Tick at least one")

    def test_old_invoice_is_a_reprint(self):
        sale = confirm_sale(self.user, self.basket(5), customer=self.customer, amount_paid=Decimal("0"))
        url = reverse("invoice", args=[sale.pk])
        self.assertNotContains(self.client.get(url), "REPRINT")
        Sale.objects.filter(pk=sale.pk).update(timestamp=timezone.now() - timedelta(days=4))
        self.assertContains(self.client.get(url), "REPRINT")
        self.assertContains(self.client.get(reverse("my_sales")), url)
        self.client.login(username="other", password="pw12345!")
        self.assertEqual(self.client.get(url).status_code, 404)
