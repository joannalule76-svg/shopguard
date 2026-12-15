from datetime import timedelta
from decimal import Decimal

from django.conf import settings
from django.core.validators import MinValueValidator
from django.db import models
from django.utils import timezone


# This tells you about the inventory item and its attributes.
class InventoryItem(models.Model):
    sku = models.CharField("Item ID", max_length=20, unique=True)
    name = models.CharField(max_length=100)

    cost_price = models.DecimalField(max_digits=10, decimal_places=2)
    selling_price = models.DecimalField(max_digits=10, decimal_places=2)
    min_price = models.DecimalField(max_digits=10, decimal_places=2)
    stock_quantity = models.PositiveIntegerField(default=0)

    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"{self.sku} - {self.name}"


# A registered customer who may take items on credit.
class Customer(models.Model):
    name = models.CharField(max_length=100)
    phone = models.CharField(max_length=20, blank=True, default="")
    credit_limit = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=0,
        help_text="The most this customer may owe at one time. 0 means no credit.",
    )
    credit_days = models.PositiveIntegerField(
        default=14,
        help_text="Days the customer has to pay after taking items on credit.",
    )
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.name


class Sale(models.Model):
    cashier = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    timestamp = models.DateTimeField(auto_now_add=True)
    customer = models.ForeignKey(
        Customer,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="sales",
    )
    customer_name = models.CharField(max_length=100, blank=True, default="")
    total_amount = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    amount_on_credit = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    due_date = models.DateField(null=True, blank=True)

    def __str__(self):
        return f"Sale #{self.pk} - {self.timestamp:%Y-%m-%d %H:%M}"


# The individual items sold in a sale.
class SaleLine(models.Model):
    sale = models.ForeignKey(Sale, on_delete=models.PROTECT, related_name="lines")
    item = models.ForeignKey(
        InventoryItem,
        on_delete=models.PROTECT,
        related_name="sale_lines",
    )
    quantity = models.PositiveIntegerField()
    unit_price_listed = models.DecimalField(max_digits=12, decimal_places=2)
    unit_price_charged = models.DecimalField(max_digits=12, decimal_places=2)
    unit_cost_price = models.DecimalField(max_digits=12, decimal_places=2)
    line_total = models.DecimalField(max_digits=14, decimal_places=2)
    closing_stock = models.PositiveIntegerField()

    def __str__(self):
        return f"{self.item.sku} x{self.quantity} (Sale #{self.sale_id})"


# The daily cash book and daily totals.
class DailyBalance(models.Model):
    date = models.DateField(unique=True)
    total_cash = models.DecimalField(max_digits=16, decimal_places=2, default=0)
    credit_given = models.DecimalField(max_digits=16, decimal_places=2, default=0)
    repayments_received = models.DecimalField(max_digits=16, decimal_places=2, default=0)
    total_items_sold = models.PositiveIntegerField(default=0)
    transaction_count = models.PositiveIntegerField(default=0)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"{self.date} - {self.total_cash}"


class SaleReversal(models.Model):
    PENDING = "pending"
    ACCEPTED = "accepted"
    REJECTED = "rejected"

    STATUS_CHOICES = [
        (PENDING, "Pending (waiting for the owner)"),
        (ACCEPTED, "Accepted"),
        (REJECTED, "Rejected"),
    ]

    sale_line = models.ForeignKey(
        SaleLine,
        on_delete=models.PROTECT,
        related_name="reversals",
    )
    reversed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        help_text="The shopkeeper who asked for this reversal.",
    )
    reason = models.CharField(max_length=100)
    timestamp = models.DateTimeField(auto_now_add=True)

    status = models.CharField(
        max_length=10,
        choices=STATUS_CHOICES,
        default=PENDING,
    )
    decided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="reversal_decisions",
        help_text="The owner who accepted or rejected the request.",
    )
    decided_at = models.DateTimeField(null=True, blank=True)

    # Filled in only when the owner accepts the request.
    cash_refunded = models.DecimalField(
        max_digits=14,
        decimal_places=2,
        default=0,
    )
    credit_cancelled = models.DecimalField(
        max_digits=14,
        decimal_places=2,
        default=0,
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["sale_line"],
                condition=models.Q(status__in=["pending", "accepted"]),
                name="one_live_reversal_per_sale_line",
            ),
        ]

    def __str__(self):
        return (
            f"Reversal of {self.sale_line} - "
            f"{self.reason} ({self.get_status_display()})"
        )


# Money received from a customer to pay down what they owe.
class Payment(models.Model):
    customer = models.ForeignKey(
        Customer,
        on_delete=models.PROTECT,
        related_name="payments",
    )
    amount = models.DecimalField(max_digits=14, decimal_places=2)
    received_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
    )
    timestamp = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"Payment #{self.pk} - {self.customer} - {self.amount}"


# Permission from the owner for one customer to go past the normal credit rules for a week.
class CreditApproval(models.Model):
    APPROVAL_DAYS = 7

    customer = models.ForeignKey(
        Customer,
        on_delete=models.PROTECT,
        related_name="credit_approvals",
    )
    extra_amount = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        validators=[MinValueValidator(Decimal("0.01"))],
        help_text="Extra credit allowed on top of the customer's normal limit.",
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
    )
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField(editable=False)

    def save(self, *args, **kwargs):
        # A new approval always lasts a week from now.
        if self.expires_at is None:
            self.expires_at = timezone.now() + timedelta(days=self.APPROVAL_DAYS)
        super().save(*args, **kwargs)

    def __str__(self):
        return f"Approval #{self.pk} - {self.customer} - extra {self.extra_amount}"


# A record of stock coming in or being taken off after a count.
class StockMovement(models.Model):
    RECEIVED = "received"
    CORRECTION = "correction"
    KIND_CHOICES = [
        (RECEIVED, "Stock received (adds to stock)"),
        (CORRECTION, "Correction (removes from stock)"),
    ]

    item = models.ForeignKey(
        InventoryItem,
        on_delete=models.PROTECT,
        related_name="stock_movements",
    )
    kind = models.CharField(max_length=12, choices=KIND_CHOICES, default=RECEIVED)
    quantity = models.PositiveIntegerField(
        validators=[MinValueValidator(1)],
        help_text="How many units came in, or how many are being taken off.",
    )
    new_cost_price = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        null=True,
        blank=True,
        validators=[MinValueValidator(Decimal("0.01"))],
        help_text="Optional. Only when stock is received at a new cost price.",
    )
    note = models.CharField(
        "Note / reason",
        max_length=200,
        blank=True,
        default="",
        help_text="Supplier or delivery details. A correction must have a reason.",
    )
    stock_after = models.PositiveIntegerField(editable=False)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
    )
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        sign = "+" if self.kind == self.RECEIVED else "-"
        return f"{self.item} {sign}{self.quantity}"