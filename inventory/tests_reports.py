from datetime import timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.urls import reverse
from django.utils import timezone

from .models import Sale
from .services import confirm_sale, record_payment
from .tests import ShopTestCase


class DebtReportTests(ShopTestCase):
    def setUp(self):
        super().setUp()
        get_user_model().objects.create_superuser("owner", password="pw12345!")
        self.url = reverse("debt_report")

    def owe(self, days_late=None):
        sale = confirm_sale(self.user, self.basket(5), customer=self.customer, amount_paid=Decimal("0"))
        if days_late:
            Sale.objects.filter(pk=sale.pk).update(
                due_date=timezone.localdate() - timedelta(days=days_late)
            )

    def rows(self, query=""):
        self.client.login(username="owner", password="pw12345!")
        return self.client.get(self.url + query).context["rows"]

    def test_shopkeeper_is_refused(self):
        self.client.login(username="cashier", password="pw12345!")
        self.assertEqual(self.client.get(self.url).status_code, 403)

    def test_overdue_customer_with_reminder(self):
        self.owe(days_late=3)
        record_payment(self.user, self.customer, Decimal("1000"))
        row = self.rows("?show=overdue")[0]
        self.assertEqual(row["owed"], Decimal("4000"))
        self.assertEqual(row["overdue"], Decimal("4000"))
        self.assertEqual(row["days_late"], 3)
        self.assertIn("UGX 4,000", row["message"])
        self.assertIn("overdue", row["message"])

    def test_not_yet_due_is_left_off_the_overdue_list(self):
        self.owe()
        self.assertEqual(self.rows("?show=overdue"), [])
        row = self.rows()[0]
        self.assertEqual(row["days_late"], 0)
        self.assertIn("Please pay by", row["message"])

    def test_paid_up_customer_is_not_listed(self):
        self.owe()
        record_payment(self.user, self.customer, Decimal("5000"))
        self.assertEqual(self.rows(), [])

    def test_admin_customer_list_links_to_report(self):
        self.client.login(username="owner", password="pw12345!")
        response = self.client.get(reverse("admin:inventory_customer_changelist"))
        self.assertContains(response, self.url)
