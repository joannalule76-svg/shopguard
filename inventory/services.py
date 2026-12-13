from datetime import timedelta
from decimal import Decimal

from django.db import transaction
from django.db.models import F, Max, Sum
from django.utils import timezone

from .models import (
    CreditApproval, Customer, DailyBalance, InventoryItem, Payment, Sale, SaleLine, StockMovement,
)


class SaleError(Exception):
    """A sale could not be completed. The message is safe to show the shopkeeper."""


def customer_balance(customer):
    """What the customer owes: credit given on their sales, minus their payments."""
    credit = Sale.objects.filter(customer=customer).aggregate(t=Sum("amount_on_credit"))["t"] or Decimal("0.00")
    paid = Payment.objects.filter(customer=customer).aggregate(t=Sum("amount"))["t"] or Decimal("0.00")
    return credit - paid


def credit_status(customer):
    """Returns (balance, overdue) for a customer.

    balance: what they owe in total.
    overdue: the part of that balance that belongs to credit sales already past
    their due date. Payments are counted against the oldest credit sales first.
    """
    today = timezone.localdate()
    paid = Payment.objects.filter(customer=customer).aggregate(t=Sum("amount"))["t"] or Decimal("0.00")
    balance = Decimal("0.00")
    overdue = Decimal("0.00")
    credit_sales = Sale.objects.filter(customer=customer, amount_on_credit__gt=0).order_by("timestamp", "pk")
    for sale in credit_sales:
        covered = min(paid, sale.amount_on_credit)
        paid -= covered
        outstanding = sale.amount_on_credit - covered
        balance += outstanding
        if outstanding > 0 and sale.due_date and sale.due_date < today:
            overdue += outstanding
    return balance, overdue


def active_credit_extra(customer):
    """The extra credit the owner has approved for this customer right now, or None.

    An approval lasts a week. If there is more than one active, the biggest one counts.
    """
    return CreditApproval.objects.filter(
        customer=customer, expires_at__gt=timezone.now()
    ).aggregate(m=Max("extra_amount"))["m"]


@transaction.atomic
def record_payment(user, customer, amount):
    """Records money received from a customer to pay down what they owe."""
    if customer is None:
        raise SaleError("Choose the customer who is paying. Nothing was saved.")
    if amount is None or amount <= 0:
        raise SaleError("The payment must be more than zero. Nothing was saved.")

    # Read the customer fresh from the database
    customer = Customer.objects.filter(pk=customer.pk).first()
    if customer is None:
        raise SaleError("That customer no longer exists. Nothing was saved.")

    owed = customer_balance(customer)
    if owed <= 0:
        raise SaleError(f"{customer.name} does not owe anything. Nothing was saved.")
    if amount > owed:
        raise SaleError(f"{customer.name} owes {owed}. A payment cannot be more than that. Nothing was saved.")

    payment = Payment.objects.create(customer=customer, amount=amount, received_by=user)

    # Repayments are counted on their own line of today's cash book
    balance, _ = DailyBalance.objects.get_or_create(date=timezone.localdate())
    DailyBalance.objects.filter(pk=balance.pk).update(
        repayments_received=F("repayments_received") + amount,
        updated_at=timezone.now(),
    )
    return payment


@transaction.atomic
def confirm_sale(user, basket, customer=None, amount_paid=None, customer_name=""):
    if not basket:
        raise SaleError("The sale is empty. Add at least one item first.")

    # The total, worked out from the prices in the draft
    total = sum((Decimal(e["price"]) * e["quantity"] for e in basket), Decimal("0.00"))

    # How much is paid now, and how much is left on credit
    if amount_paid is None:
        amount_paid = total
    if amount_paid < 0 or amount_paid > total:
        raise SaleError("The amount paid must be between 0 and the sale total. Nothing was saved.")
    on_credit = total - amount_paid

    # Read the customer fresh from the database
    if customer is not None:
        customer = Customer.objects.filter(pk=customer.pk).first()
        if customer is None:
            raise SaleError("That customer no longer exists. Nothing was saved.")

    # Credit rules (checked before any stock is touched)
    due_date = None
    if on_credit > 0:
        if customer is None:
            raise SaleError("Credit can only be given to a registered customer. Nothing was saved.")
        if not customer.is_active:
            raise SaleError(f"{customer.name} is not allowed credit. Nothing was saved.")

        extra = active_credit_extra(customer)  # None when the owner has not approved anything
        if extra is None:
            # Normal rules: needs a credit limit, and must not be overdue
            if customer.credit_limit <= 0:
                raise SaleError(f"{customer.name} is not allowed credit. Nothing was saved.")
            _, overdue = credit_status(customer)
            if overdue > 0:
                raise SaleError(
                    f"{customer.name} has an overdue balance and cannot take more credit. "
                    "Receive a payment first, or ask the owner to approve. Nothing was saved."
                )
            ceiling = customer.credit_limit
        else:
            # The owner has approved extra credit: the limit goes up and overdue no longer blocks
            ceiling = customer.credit_limit + extra

        if customer_balance(customer) + on_credit > ceiling:
            raise SaleError(f"This sale would take {customer.name} over their credit limit. Nothing was saved.")
        due_date = timezone.localdate() + timedelta(days=customer.credit_days)

    prepared_lines = []
    total_units = 0

    for entry in basket:
        quantity = entry["quantity"]
        price = Decimal(entry["price"])

        # Re-check everything now: this is the check that counts
        item = InventoryItem.objects.filter(pk=entry["item_id"]).first()
        if item is None:
            raise SaleError("An item in this sale no longer exists. Nothing was saved.")
        if not item.is_active:
            raise SaleError(f"{item.name} is not available for sale. Nothing was saved.")
        if price < item.min_price:
            raise SaleError(f"The price for {item.name} is below the allowed minimum. Nothing was saved.")

        # Take the stock off, only if enough is left
        taken = InventoryItem.objects.filter(
            pk=item.pk, stock_quantity__gte=quantity
        ).update(stock_quantity=F("stock_quantity") - quantity)
        if taken == 0:
            raise SaleError(f"Not enough stock of {item.name}. Nothing was saved.")

        item.refresh_from_db()  # now holds the stock left after this line
        prepared_lines.append({
            "item": item,
            "quantity": quantity,
            "listed": item.selling_price,
            "charged": price,
            "cost": item.cost_price,
            "line_total": price * quantity,
            "closing_stock": item.stock_quantity,
        })
        total_units += quantity

    # Every check passed: now write the permanent records
    walk_in_name = "" if customer else (customer_name or "").strip()[:100]
    sale = Sale.objects.create(
        cashier=user,
        customer=customer,
        customer_name=walk_in_name,
        total_amount=total,
        amount_on_credit=on_credit,
        due_date=due_date,
    )
    for line in prepared_lines:
        SaleLine.objects.create(
            sale=sale,
            item=line["item"],
            quantity=line["quantity"],
            unit_price_listed=line["listed"],
            unit_price_charged=line["charged"],
            unit_cost_price=line["cost"],
            line_total=line["line_total"],
            closing_stock=line["closing_stock"],
        )

    # Add this sale to today's cash book: only the money paid now counts as cash
    balance, _ = DailyBalance.objects.get_or_create(date=timezone.localdate())
    DailyBalance.objects.filter(pk=balance.pk).update(
        total_cash=F("total_cash") + amount_paid,
        credit_given=F("credit_given") + on_credit,
        total_items_sold=F("total_items_sold") + total_units,
        transaction_count=F("transaction_count") + 1,
        updated_at=timezone.now(),
    )

    return sale


def check_stock_movement(item, kind, quantity, note, new_cost_price):
    """Raises SaleError if this stock movement is not allowed. Nothing is changed here."""
    if item is None:
        raise SaleError("Choose an item. Nothing was saved.")
    if kind not in (StockMovement.RECEIVED, StockMovement.CORRECTION):
        raise SaleError("Choose whether stock was received or corrected. Nothing was saved.")
    if quantity is None or quantity <= 0:
        raise SaleError("The quantity must be more than zero. Nothing was saved.")
    if new_cost_price is not None and new_cost_price <= 0:
        raise SaleError("The cost price must be more than zero. Nothing was saved.")
    if kind == StockMovement.CORRECTION:
        if not (note or "").strip():
            raise SaleError("A correction needs a reason. Nothing was saved.")
        if new_cost_price is not None:
            raise SaleError("A cost price can only be set when stock is received. Nothing was saved.")
        if quantity > item.stock_quantity:
            raise SaleError(f"Cannot take off more than is in stock for {item.name}. Nothing was saved.")


@transaction.atomic
def apply_stock_movement(user, movement):
    """Applies a new, unsaved StockMovement to the item's stock and saves the record.

    The stock change and the permanent record are saved together, or not at all.
    """
    # Read the item fresh from the database
    item = InventoryItem.objects.filter(pk=movement.item_id).first()
    note = (movement.note or "").strip()
    check_stock_movement(item, movement.kind, movement.quantity, note, movement.new_cost_price)

    if movement.kind == StockMovement.RECEIVED:
        InventoryItem.objects.filter(pk=item.pk).update(
            stock_quantity=F("stock_quantity") + movement.quantity,
            updated_at=timezone.now(),
        )
        if movement.new_cost_price is not None:
            InventoryItem.objects.filter(pk=item.pk).update(cost_price=movement.new_cost_price)
    else:
        # Take the stock off, only if enough is left
        taken = InventoryItem.objects.filter(
            pk=item.pk, stock_quantity__gte=movement.quantity
        ).update(stock_quantity=F("stock_quantity") - movement.quantity, updated_at=timezone.now())
        if taken == 0:
            raise SaleError(f"Cannot take off more than is in stock for {item.name}. Nothing was saved.")

    item.refresh_from_db()
    movement.note = note
    movement.stock_after = item.stock_quantity
    movement.created_by = user
    movement.save()
    return movement