from decimal import Decimal

from django.contrib.auth import get_user_model
from django.urls import reverse

from .models import Expense
from .services import SaleError, confirm_sale, record_expense, void_expense
from .tests import ShopTestCase


class ExpenseTests(ShopTestCase):
    def setUp(self):
        super().setUp()
        self.owner = get_user_model().objects.create_superuser("owner", password="pw12345!")

    def test_record_and_void(self):
        expense = record_expense(self.user, Decimal("300"), "Transport")
        self.assertEqual(self.today_book().expenses, Decimal("300"))
        with self.assertRaises(SaleError):
            void_expense(self.user, expense.pk)
        void_expense(self.owner, expense.pk)
        self.assertEqual(self.today_book().expenses, 0)
        with self.assertRaises(SaleError):
            void_expense(self.owner, expense.pk)
        self.assertEqual(Expense.objects.count(), 1)

    def test_bad_entries_are_refused(self):
        for amount, reason in ((Decimal("0"), "x"), (Decimal("-5"), "x"), (Decimal("5"), " ")):
            with self.assertRaises(SaleError):
                record_expense(self.user, amount, reason)
        self.assertEqual(Expense.objects.count(), 0)

    def test_screens_and_totals(self):
        confirm_sale(self.user, self.basket(2))
        self.client.login(username="cashier", password="pw12345!")
        self.client.post(reverse("expenses"), {"amount": "300", "reason": "Lunch"})
        self.assertContains(self.client.get(reverse("expenses")), "Lunch")
        context = self.client.get(reverse("todays_sales")).context
        self.assertEqual(context["total_cash_in"], Decimal("1700"))

        self.client.login(username="owner", password="pw12345!")
        report = self.client.get(reverse("profit_report")).context
        self.assertEqual(report["net_profit"], report["profit_total"] - 300)
        self.assertContains(self.client.get(reverse("admin:inventory_expense_changelist")), "Lunch")
        page = reverse("admin:inventory_dailybalance_change", args=[self.today_book().pk])
        self.assertContains(self.client.get(page), "1700")
