from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.urls import reverse
from django.utils import timezone

from .models import DailyBalance, InventoryItem, Payment, PaymentCorrection
from .services import (
    SaleError,
    accept_payment_correction,
    confirm_sale,
    customer_balance,
    record_payment,
    reject_payment_correction,
    request_payment_correction,
)
from .tests import ShopTestCase


class PaymentVoidTests(ShopTestCase):
    def setUp(self):
        super().setUp()
        self.owner = get_user_model().objects.create_superuser("owner", password="pw12345!")
        self.other = get_user_model().objects.create_user("other", password="pw12345!")
        confirm_sale(self.user, self.basket(5), customer=self.customer, amount_paid=Decimal("0"))
        self.payment = record_payment(self.user, self.customer, Decimal("1500"))

    def book(self):
        return DailyBalance.objects.get(date=timezone.localdate())

    def ask(self):
        return request_payment_correction(self.user, self.payment.pk, "Typed wrong amount")

    def test_request_alone_changes_nothing(self):
        self.ask()
        self.assertEqual(customer_balance(self.customer), Decimal("3500"))
        self.assertEqual(self.book().repayments_received, Decimal("1500"))

    def test_accept_restores_debt_and_cash_book_and_keeps_history(self):
        accept_payment_correction(self.owner, self.ask().pk)
        self.assertEqual(customer_balance(self.customer), Decimal("5000"))
        self.assertEqual(self.book().repayments_received, Decimal("0"))
        self.assertTrue(Payment.objects.filter(pk=self.payment.pk).exists())
        record_payment(self.user, self.customer, Decimal("1000"))
        self.assertEqual(customer_balance(self.customer), Decimal("4000"))
        self.assertEqual(self.book().repayments_received, Decimal("1000"))

    def test_reject_changes_nothing_and_allows_asking_again(self):
        reject_payment_correction(self.owner, self.ask().pk)
        self.assertEqual(customer_balance(self.customer), Decimal("3500"))
        self.ask()

    def test_rules(self):
        with self.assertRaises(SaleError):
            request_payment_correction(self.other, self.payment.pk, "Not mine")
        with self.assertRaises(SaleError):
            request_payment_correction(self.user, self.payment.pk, "  ")
        correction = self.ask()
        with self.assertRaises(SaleError):
            self.ask()
        with self.assertRaises(SaleError):
            accept_payment_correction(self.user, correction.pk)
        accept_payment_correction(self.owner, correction.pk)
        with self.assertRaises(SaleError):
            accept_payment_correction(self.owner, correction.pk)
        self.assertEqual(self.book().repayments_received, Decimal("0"))

    def test_screens(self):
        self.client.login(username="cashier", password="pw12345!")
        self.assertContains(self.client.get(reverse("my_payments")), "Ask to void")
        url = reverse("request_void", args=[self.payment.pk])
        self.assertEqual(self.client.get(url).status_code, 405)
        self.client.post(url, {"reason": "Wrong amount"})
        self.assertContains(self.client.get(reverse("todays_sales")), "VOID PENDING")
        correction = PaymentCorrection.objects.get()

        self.client.login(username="owner", password="pw12345!")
        changelist = reverse("admin:inventory_paymentcorrection_changelist")
        self.client.post(changelist, {"action": "accept_selected", "_selected_action": [correction.pk]})
        self.assertEqual(customer_balance(self.customer), Decimal("5000"))
        self.assertEqual(self.client.get(reverse("admin:inventory_payment_changelist")).status_code, 200)

        self.client.login(username="cashier", password="pw12345!")
        context = self.client.get(reverse("todays_sales")).context
        self.assertEqual(context["total_cash_in"], Decimal("0"))
        self.assertContains(
            self.client.get(reverse("payment_receipt", args=[self.payment.pk])), "VOIDED"
        )


class PriceValidationTests(ShopTestCase):
    def test_bad_prices_are_refused(self):
        for cost, selling, minimum in (("0", "100", "50"), ("10", "100", "200"), ("10", "100", "-1")):
            item = InventoryItem(
                sku="BAD", name="Bad", cost_price=Decimal(cost),
                selling_price=Decimal(selling), min_price=Decimal(minimum),
            )
            with self.assertRaises(ValidationError):
                item.full_clean()
