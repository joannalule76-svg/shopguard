from datetime import timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.urls import reverse
from django.utils import timezone

from .models import CreditApproval, Customer, Sale
from .services import SaleError, confirm_sale, credit_status, record_payment
from .tests import ShopTestCase


class CreditRuleTests(ShopTestCase):
    """Normal rules, with no approval: limit and overdue both block credit."""

    def make_overdue(self, units=3):
        sale = confirm_sale(self.user, self.basket(units), customer=self.customer, amount_paid=Decimal("0"))
        Sale.objects.filter(pk=sale.pk).update(due_date=timezone.localdate() - timedelta(days=1))
        return sale

    def test_overdue_customer_cannot_take_more_credit(self):
        self.make_overdue(3)  # owes 3000, overdue
        stock_before = self.item.__class__.objects.get(pk=self.item.pk).stock_quantity
        with self.assertRaises(SaleError) as ctx:
            confirm_sale(self.user, self.basket(1), customer=self.customer, amount_paid=Decimal("0"))
        self.assertIn("overdue", str(ctx.exception))
        self.assertEqual(Sale.objects.count(), 1)  # nothing new was saved
        self.item.refresh_from_db()
        self.assertEqual(self.item.stock_quantity, stock_before)

    def test_overdue_customer_can_still_buy_and_pay_in_full(self):
        self.make_overdue(3)
        sale = confirm_sale(self.user, self.basket(1), customer=self.customer, amount_paid=Decimal("1000"))
        self.assertEqual(sale.amount_on_credit, Decimal("0"))

    def test_customer_can_take_credit_again_after_paying_the_overdue_part(self):
        self.make_overdue(3)
        record_payment(self.user, self.customer, Decimal("3000"))
        self.assertEqual(credit_status(self.customer), (Decimal("0"), Decimal("0")))
        sale = confirm_sale(self.user, self.basket(1), customer=self.customer, amount_paid=Decimal("0"))
        self.assertEqual(sale.amount_on_credit, Decimal("1000"))

    def test_customer_with_debt_that_is_not_overdue_can_take_credit(self):
        confirm_sale(self.user, self.basket(3), customer=self.customer, amount_paid=Decimal("0"))
        sale = confirm_sale(self.user, self.basket(1), customer=self.customer, amount_paid=Decimal("0"))
        self.assertEqual(sale.amount_on_credit, Decimal("1000"))

    def test_over_limit_is_still_refused(self):
        with self.assertRaises(SaleError):
            confirm_sale(self.user, self.basket(11), customer=self.customer, amount_paid=Decimal("0"))


class CreditApprovalTests(ShopTestCase):
    def setUp(self):
        super().setUp()
        self.owner = get_user_model().objects.create_superuser("owner", password="pw12345!")

    def approve(self, customer=None, extra="5000"):
        return CreditApproval.objects.create(
            customer=customer or self.customer, extra_amount=Decimal(extra), created_by=self.owner,
        )

    def go_overdue(self, units=3):
        sale = confirm_sale(self.user, self.basket(units), customer=self.customer, amount_paid=Decimal("0"))
        Sale.objects.filter(pk=sale.pk).update(due_date=timezone.localdate() - timedelta(days=1))

    def test_approval_lasts_one_week(self):
        approval = self.approve()
        gap = approval.expires_at - approval.created_at
        self.assertAlmostEqual(gap.total_seconds(), timedelta(days=7).total_seconds(), delta=5)

    def test_approval_allows_credit_above_the_limit_up_to_the_extra(self):
        self.approve(extra="5000")  # limit 10000 + 5000 = 15000
        sale = confirm_sale(self.user, self.basket(15), customer=self.customer, amount_paid=Decimal("0"))
        self.assertEqual(sale.amount_on_credit, Decimal("15000"))
        with self.assertRaises(SaleError):
            confirm_sale(self.user, self.basket(1), customer=self.customer, amount_paid=Decimal("0"))

    def test_approval_does_not_allow_more_than_limit_plus_extra(self):
        self.approve(extra="5000")
        with self.assertRaises(SaleError):
            confirm_sale(self.user, self.basket(16), customer=self.customer, amount_paid=Decimal("0"))
        self.assertEqual(Sale.objects.count(), 0)

    def test_approval_lets_an_overdue_customer_take_credit(self):
        self.go_overdue(3)
        self.approve(extra="1000")
        sale = confirm_sale(self.user, self.basket(1), customer=self.customer, amount_paid=Decimal("0"))
        self.assertEqual(sale.amount_on_credit, Decimal("1000"))

    def test_approval_opens_credit_for_a_customer_with_no_limit(self):
        no_credit = Customer.objects.create(name="One-off", credit_limit=0)
        with self.assertRaises(SaleError):
            confirm_sale(self.user, self.basket(1), customer=no_credit, amount_paid=Decimal("0"))
        self.approve(customer=no_credit, extra="2000")
        sale = confirm_sale(self.user, self.basket(2), customer=no_credit, amount_paid=Decimal("0"))
        self.assertEqual(sale.amount_on_credit, Decimal("2000"))

    def test_expired_approval_is_ignored(self):
        approval = self.approve(extra="5000")
        CreditApproval.objects.filter(pk=approval.pk).update(expires_at=timezone.now() - timedelta(minutes=1))
        with self.assertRaises(SaleError):
            confirm_sale(self.user, self.basket(11), customer=self.customer, amount_paid=Decimal("0"))

    def test_approval_just_before_expiry_still_works(self):
        approval = self.approve(extra="5000")
        CreditApproval.objects.filter(pk=approval.pk).update(expires_at=timezone.now() + timedelta(minutes=1))
        sale = confirm_sale(self.user, self.basket(11), customer=self.customer, amount_paid=Decimal("0"))
        self.assertEqual(sale.amount_on_credit, Decimal("11000"))

    def test_approval_for_one_customer_does_not_help_another(self):
        other = Customer.objects.create(name="Other", credit_limit="10000")
        self.approve(customer=other, extra="5000")
        with self.assertRaises(SaleError):
            confirm_sale(self.user, self.basket(11), customer=self.customer, amount_paid=Decimal("0"))

    def test_approval_never_helps_an_inactive_customer(self):
        self.approve()
        Customer.objects.filter(pk=self.customer.pk).update(is_active=False)
        with self.assertRaises(SaleError):
            confirm_sale(self.user, self.basket(1), customer=self.customer, amount_paid=Decimal("0"))

    def test_when_approval_ends_the_normal_rules_come_back(self):
        approval = self.approve(extra="5000")
        confirm_sale(self.user, self.basket(12), customer=self.customer, amount_paid=Decimal("0"))  # 12000
        CreditApproval.objects.filter(pk=approval.pk).update(expires_at=timezone.now() - timedelta(minutes=1))
        with self.assertRaises(SaleError):
            confirm_sale(self.user, self.basket(1), customer=self.customer, amount_paid=Decimal("0"))

    def test_the_biggest_active_approval_counts(self):
        self.approve(extra="1000")
        self.approve(extra="5000")
        sale = confirm_sale(self.user, self.basket(15), customer=self.customer, amount_paid=Decimal("0"))
        self.assertEqual(sale.amount_on_credit, Decimal("15000"))


class CreditApprovalAdminTests(ShopTestCase):
    def setUp(self):
        super().setUp()
        self.owner = get_user_model().objects.create_superuser("owner", password="pw12345!")

    def test_owner_creates_an_approval_in_the_admin_and_it_is_recorded(self):
        self.client.login(username="owner", password="pw12345!")
        response = self.client.post(reverse("admin:inventory_creditapproval_add"), {
            "customer": self.customer.pk, "extra_amount": "3000",
        })
        self.assertEqual(response.status_code, 302)
        approval = CreditApproval.objects.get()
        self.assertEqual(approval.created_by, self.owner)
        self.assertEqual(approval.extra_amount, Decimal("3000"))
        self.assertGreater(approval.expires_at, timezone.now() + timedelta(days=6))

    def test_zero_or_negative_extra_is_refused(self):
        self.client.login(username="owner", password="pw12345!")
        for amount in ("0", "-100"):
            self.client.post(reverse("admin:inventory_creditapproval_add"), {
                "customer": self.customer.pk, "extra_amount": amount,
            })
        self.assertEqual(CreditApproval.objects.count(), 0)

    def test_shopkeeper_cannot_open_the_approval_screen(self):
        self.client.login(username="cashier", password="pw12345!")
        response = self.client.get(reverse("admin:inventory_creditapproval_add"))
        self.assertEqual(response.status_code, 302)  # sent to the admin login
        self.assertEqual(CreditApproval.objects.count(), 0)

    def test_an_approval_cannot_be_changed_or_deleted(self):
        approval = CreditApproval.objects.create(
            customer=self.customer, extra_amount=Decimal("1000"), created_by=self.owner,
        )
        self.client.login(username="owner", password="pw12345!")
        change = reverse("admin:inventory_creditapproval_change", args=[approval.pk])
        delete = reverse("admin:inventory_creditapproval_delete", args=[approval.pk])
        self.assertEqual(self.client.post(change, {"customer": self.customer.pk, "extra_amount": "999999"}).status_code, 403)
        self.assertEqual(self.client.post(delete, {"post": "yes"}).status_code, 403)
        approval.refresh_from_db()
        self.assertEqual(approval.extra_amount, Decimal("1000"))