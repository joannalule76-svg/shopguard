from datetime import timedelta
from decimal import Decimal, ROUND_HALF_UP

from django.db import transaction
from django.db.models import F, Max, Q, Sum
from django.utils import timezone

from .models import (
    CreditApproval,
    Customer,
    DailyBalance,
    Expense,
    InventoryItem,
    Payment,
    PaymentCorrection,
    Quotation,
    QuotationLine,
    Sale,
    SaleLine,
    SaleReversal,
    StockCount,
    StockCountLine,
    StockMovement,
)


class SaleError(Exception):
    """A sale could not be completed. The message is safe to show the shopkeeper."""


def _customer_credit_sales(customer):
    """Return each sale and its credit after accepted reversal adjustments."""
    cancellations = (
        SaleReversal.objects.filter(
            status=SaleReversal.ACCEPTED,
            sale_line__sale__customer=customer,
        )
        .values("sale_line__sale_id")
        .annotate(total=Sum("credit_cancelled"))
    )
    cancelled_by_sale = {
        row["sale_line__sale_id"]: row["total"] or Decimal("0.00")
        for row in cancellations
    }

    sales = Sale.objects.filter(
        customer=customer,
        amount_on_credit__gt=0,
    ).order_by("timestamp", "pk")

    return [
        (
            sale,
            max(
                sale.amount_on_credit - cancelled_by_sale.get(sale.pk, Decimal("0.00")),
                Decimal("0.00"),
            ),
        )
        for sale in sales
    ]


def _payments_total(customer_id):
    """Money the customer has really paid. Payments the owner voided do not count."""
    return (
        Payment.objects.filter(customer_id=customer_id)
        .exclude(correction_requests__status=PaymentCorrection.ACCEPTED)
        .aggregate(t=Sum("amount"))["t"]
        or Decimal("0.00")
    )


def customer_balance(customer):
    """What the customer owes after payments and accepted reversal adjustments."""
    credit = sum(
        (credit_amount for _, credit_amount in _customer_credit_sales(customer)),
        Decimal("0.00"),
    )
    paid = _payments_total(customer.pk)
    return credit - paid


def credit_status(customer):
    """Return (balance, overdue), counting payments against the oldest credit sales first."""
    today = timezone.localdate()
    paid = _payments_total(customer.pk)
    balance = Decimal("0.00")
    overdue = Decimal("0.00")

    for sale, credit_amount in _customer_credit_sales(customer):
        covered = min(paid, credit_amount)
        paid -= covered
        outstanding = credit_amount - covered
        balance += outstanding
        if outstanding > 0 and sale.due_date and sale.due_date < today:
            overdue += outstanding

    return balance, overdue


def unpaid_credit_sales(customer):
    """Each sale still owing money, oldest first. Payments clear the oldest sales first."""
    paid = _payments_total(customer.pk)
    unpaid = []
    for sale, credit_amount in _customer_credit_sales(customer):
        covered = min(paid, credit_amount)
        paid -= covered
        if credit_amount - covered > 0:
            unpaid.append((sale, credit_amount - covered))
    return unpaid


def _sale_credit_outstanding(sale):
    """Return the amount still owed on one sale after payments and reversals."""
    if sale.customer_id is None:
        return Decimal("0.00")

    paid = _payments_total(sale.customer_id)

    for customer_sale, credit_amount in _customer_credit_sales(sale.customer):
        covered = min(paid, credit_amount)
        paid -= covered
        if customer_sale.pk == sale.pk:
            return credit_amount - covered

    return Decimal("0.00")


def active_credit_extra(customer):
    """The extra credit the owner has approved for this customer right now, or None.

    An approval lasts a week. If there is more than one active, the biggest one counts.
    """
    return CreditApproval.objects.filter(
        customer=customer,
        expires_at__gt=timezone.now(),
    ).aggregate(m=Max("extra_amount"))["m"]


@transaction.atomic
def record_payment(user, customer, amount):
    """Records money received from a customer to pay down what they owe."""
    if customer is None:
        raise SaleError("Choose the customer who is paying. Nothing was saved.")
    if amount is None or amount <= 0:
        raise SaleError("The payment must be more than zero. Nothing was saved.")

    # Read the customer fresh from the database.
    customer = Customer.objects.filter(pk=customer.pk).first()
    if customer is None:
        raise SaleError("That customer no longer exists. Nothing was saved.")

    owed = customer_balance(customer)
    if owed <= 0:
        raise SaleError(f"{customer.name} does not owe anything. Nothing was saved.")
    if amount > owed:
        raise SaleError(
            f"{customer.name} owes {owed}. A payment cannot be more than that. Nothing was saved."
        )

    payment = Payment.objects.create(
        customer=customer,
        amount=amount,
        received_by=user,
    )

    # Repayments are counted on their own line of today's cash book.
    balance, _ = DailyBalance.objects.get_or_create(date=timezone.localdate())
    DailyBalance.objects.filter(pk=balance.pk).update(
        repayments_received=F("repayments_received") + amount,
        updated_at=timezone.now(),
    )
    return payment


@transaction.atomic
def record_expense(user, amount, reason):
    """Record money spent and add it to today's cash book."""
    reason = (reason or "").strip()
    if amount is None or amount <= 0:
        raise SaleError("The expense must be more than zero. Nothing was saved.")
    if not reason:
        raise SaleError("Say what the money was spent on. Nothing was saved.")
    if len(reason) > 100:
        raise SaleError("The description must be 100 characters or fewer. Nothing was saved.")

    expense = Expense.objects.create(amount=amount, reason=reason, recorded_by=user)
    balance, _ = DailyBalance.objects.get_or_create(date=timezone.localdate())
    DailyBalance.objects.filter(pk=balance.pk).update(
        expenses=F("expenses") + amount,
        updated_at=timezone.now(),
    )
    return expense


@transaction.atomic
def void_expense(owner, expense_id):
    """The owner cancels a wrong expense. It stays in the history."""
    if not owner.is_superuser:
        raise SaleError("Only the owner can void an expense.")
    expense = Expense.objects.select_for_update().filter(pk=expense_id).first()
    if expense is None:
        raise SaleError("That expense could not be found.")
    if expense.voided_at is not None:
        raise SaleError("That expense is already voided.")

    expense.voided_by = owner
    expense.voided_at = timezone.now()
    expense.save(update_fields=["voided_by", "voided_at"])

    # Like other corrections, this comes off the cash book on the day it is made.
    balance, _ = DailyBalance.objects.get_or_create(date=timezone.localdate())
    DailyBalance.objects.filter(pk=balance.pk).update(
        expenses=F("expenses") - expense.amount,
        updated_at=timezone.now(),
    )
    return expense


def items_to_count():
    """Every item on sale, plus stopped items that should still have stock."""
    return InventoryItem.objects.filter(
        Q(is_active=True) | Q(stock_quantity__gt=0)
    ).order_by("name", "pk")


@transaction.atomic
def record_stock_count(user, kind, counts, note=""):
    """Save a blind count. `counts` is {item id: number on the shelf}. Stock is not changed."""
    if kind not in (StockCount.START, StockCount.END):
        raise SaleError("Choose start or end of shift. Nothing was saved.")
    note = (note or "").strip()
    if len(note) > 200:
        raise SaleError("The note must be 200 characters or fewer. Nothing was saved.")

    items = list(items_to_count())
    if not items:
        raise SaleError("There are no items to count.")
    if any(counts.get(item.pk) is None or counts[item.pk] < 0 for item in items):
        raise SaleError("Count every item. Type 0 if there is none. Nothing was saved.")

    stock_count = StockCount.objects.create(kind=kind, counted_by=user, note=note)
    StockCountLine.objects.bulk_create([
        StockCountLine(
            stock_count=stock_count,
            item=item,
            counted=counts[item.pk],
            system_quantity=item.stock_quantity,
            unit_cost_price=item.cost_price,
        )
        for item in items
    ])
    return stock_count


@transaction.atomic
def create_quotation(user, basket, customer=None, customer_name=""):
    """Save a pro forma invoice from the basket. Stock and cash are not touched."""
    if not basket:
        raise SaleError("Add at least one item first.")

    lines = []
    for entry in basket:
        item = InventoryItem.objects.filter(pk=entry["item_id"], is_active=True).first()
        if item is None:
            raise SaleError("An item in this list is no longer available.")
        price = Decimal(entry["price"])
        if price < item.min_price:
            raise SaleError(f"The price for {item.name} is below the allowed minimum.")
        lines.append((item, entry["quantity"], price))

    quotation = Quotation.objects.create(
        created_by=user,
        customer=customer,
        customer_name="" if customer else (customer_name or "").strip()[:100],
        total_amount=sum((price * quantity for _, quantity, price in lines), Decimal("0.00")),
    )
    QuotationLine.objects.bulk_create([
        QuotationLine(
            quotation=quotation,
            item=item,
            quantity=quantity,
            unit_price=price,
            line_total=price * quantity,
        )
        for item, quantity, price in lines
    ])
    return quotation


@transaction.atomic
def request_sale_reversal(user, sale_line_id, reason):
    """Create a pending request to reverse one item line of the user's sale."""
    reason = (reason or "").strip()
    if not reason:
        raise SaleError("Enter a reason for the reversal request. Nothing was saved.")
    if len(reason) > 100:
        raise SaleError("The reason must be 100 characters or fewer. Nothing was saved.")

    sale_line = (
        SaleLine.objects.select_related("sale")
        .filter(pk=sale_line_id)
        .first()
    )
    if sale_line is None:
        raise SaleError("That sale item could not be found. Nothing was saved.")
    if sale_line.sale.cashier_id != user.pk:
        raise SaleError("You can request a reversal only for your own sale. Nothing was saved.")

    existing_live_request = SaleReversal.objects.filter(
        sale_line=sale_line,
        status__in=[SaleReversal.PENDING, SaleReversal.ACCEPTED],
    ).exists()
    if existing_live_request:
        raise SaleError("A reversal is already pending or accepted for that sale item.")

    return SaleReversal.objects.create(
        sale_line=sale_line,
        reversed_by=user,
        reason=reason,
    )


@transaction.atomic
def accept_sale_reversal(owner, reversal_id):
    """Accept a pending request and apply its stock and money changes together."""
    if not owner.is_superuser:
        raise SaleError("Only the owner can accept a reversal.")

    reversal = (
        SaleReversal.objects.select_for_update()
        .select_related("sale_line__sale", "sale_line__item")
        .filter(pk=reversal_id)
        .first()
    )
    if reversal is None:
        raise SaleError("That reversal request could not be found.")
    if reversal.status != SaleReversal.PENDING:
        raise SaleError("Only a pending reversal request can be accepted.")

    sale_line = reversal.sale_line
    sale = sale_line.sale

    # Allocate this line its proportional share of the sale's original credit.
    if sale.total_amount > 0 and sale.amount_on_credit > 0:
        line_credit_share = (
            sale_line.line_total * sale.amount_on_credit / sale.total_amount
        ).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    else:
        line_credit_share = Decimal("0.00")

    # Never cancel more credit than remains unpaid on this sale.
    credit_cancelled = min(
        line_credit_share,
        _sale_credit_outstanding(sale),
        sale_line.line_total,
    )
    cash_refunded = sale_line.line_total - credit_cancelled

    # Return the complete item line to stock.
    InventoryItem.objects.filter(pk=sale_line.item_id).update(
        stock_quantity=F("stock_quantity") + sale_line.quantity,
        updated_at=timezone.now(),
    )

    # Record the adjustment on the day the owner accepts the request.
    balance, _ = DailyBalance.objects.get_or_create(date=timezone.localdate())
    DailyBalance.objects.filter(pk=balance.pk).update(
        total_cash=F("total_cash") - cash_refunded,
        credit_given=F("credit_given") - credit_cancelled,
        updated_at=timezone.now(),
    )

    reversal.status = SaleReversal.ACCEPTED
    reversal.decided_by = owner
    reversal.decided_at = timezone.now()
    reversal.cash_refunded = cash_refunded
    reversal.credit_cancelled = credit_cancelled
    reversal.save(update_fields=[
        "status",
        "decided_by",
        "decided_at",
        "cash_refunded",
        "credit_cancelled",
    ])
    return reversal


@transaction.atomic
def reject_sale_reversal(owner, reversal_id):
    """Reject a pending reversal request without changing stock or money."""
    if not owner.is_superuser:
        raise SaleError("Only the owner can reject a reversal.")

    reversal = (
        SaleReversal.objects.select_for_update()
        .filter(pk=reversal_id)
        .first()
    )
    if reversal is None:
        raise SaleError("That reversal request could not be found.")
    if reversal.status != SaleReversal.PENDING:
        raise SaleError("Only a pending reversal request can be rejected.")

    reversal.status = SaleReversal.REJECTED
    reversal.decided_by = owner
    reversal.decided_at = timezone.now()
    reversal.save(update_fields=["status", "decided_by", "decided_at"])
    return reversal


@transaction.atomic
def request_payment_correction(user, payment_id, reason):
    """Ask the owner to void one of the user's own payments. Nothing changes yet."""
    reason = (reason or "").strip()
    if not reason:
        raise SaleError("Enter a reason for voiding the payment. Nothing was saved.")
    if len(reason) > 100:
        raise SaleError("The reason must be 100 characters or fewer. Nothing was saved.")

    payment = Payment.objects.filter(pk=payment_id).first()
    if payment is None:
        raise SaleError("That payment could not be found. Nothing was saved.")
    if payment.received_by_id != user.pk:
        raise SaleError("You can ask to void only a payment you received. Nothing was saved.")

    if PaymentCorrection.objects.filter(
        payment=payment,
        status__in=[PaymentCorrection.PENDING, PaymentCorrection.ACCEPTED],
    ).exists():
        raise SaleError("A void is already pending or accepted for that payment.")

    return PaymentCorrection.objects.create(
        payment=payment,
        requested_by=user,
        reason=reason,
    )


def _pending_correction(owner, correction_id):
    """The pending request the owner is deciding on."""
    if not owner.is_superuser:
        raise SaleError("Only the owner can decide on a payment void.")
    correction = (
        PaymentCorrection.objects.select_for_update()
        .select_related("payment")
        .filter(pk=correction_id)
        .first()
    )
    if correction is None:
        raise SaleError("That void request could not be found.")
    if correction.status != PaymentCorrection.PENDING:
        raise SaleError("Only a pending void request can be accepted or rejected.")
    return correction


@transaction.atomic
def accept_payment_correction(owner, correction_id):
    """Void the payment: the debt comes back and the money leaves today's cash book."""
    correction = _pending_correction(owner, correction_id)
    amount = correction.payment.amount

    # The original payment stays in history. Only its effect is cancelled.
    balance, _ = DailyBalance.objects.get_or_create(date=timezone.localdate())
    DailyBalance.objects.filter(pk=balance.pk).update(
        repayments_received=F("repayments_received") - amount,
        updated_at=timezone.now(),
    )

    correction.status = PaymentCorrection.ACCEPTED
    correction.decided_by = owner
    correction.decided_at = timezone.now()
    correction.amount_reversed = amount
    correction.save(update_fields=["status", "decided_by", "decided_at", "amount_reversed"])
    return correction


@transaction.atomic
def reject_payment_correction(owner, correction_id):
    """Refuse the request. The payment stays as it was."""
    correction = _pending_correction(owner, correction_id)
    correction.status = PaymentCorrection.REJECTED
    correction.decided_by = owner
    correction.decided_at = timezone.now()
    correction.save(update_fields=["status", "decided_by", "decided_at"])
    return correction


@transaction.atomic
def confirm_sale(user, basket, customer=None, amount_paid=None, customer_name=""):
    if not basket:
        raise SaleError("The sale is empty. Add at least one item first.")

    # The total, worked out from the prices in the draft.
    total = sum(
        (Decimal(entry["price"]) * entry["quantity"] for entry in basket),
        Decimal("0.00"),
    )

    # How much is paid now, and how much is left on credit.
    if amount_paid is None:
        amount_paid = total
    if amount_paid < 0 or amount_paid > total:
        raise SaleError("The amount paid must be between 0 and the sale total. Nothing was saved.")
    on_credit = total - amount_paid

    # Read the customer fresh from the database.
    if customer is not None:
        customer = Customer.objects.filter(pk=customer.pk).first()
        if customer is None:
            raise SaleError("That customer no longer exists. Nothing was saved.")

    # Credit rules (checked before any stock is touched).
    due_date = None
    if on_credit > 0:
        if customer is None:
            raise SaleError("Credit can only be given to a registered customer. Nothing was saved.")
        if not customer.is_active:
            raise SaleError(f"{customer.name} is not allowed credit. Nothing was saved.")

        extra = active_credit_extra(customer)
        if extra is None:
            # Normal rules: needs a credit limit, and must not be overdue.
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
            # The owner has approved extra credit: the limit goes up and overdue no longer blocks.
            ceiling = customer.credit_limit + extra

        if customer_balance(customer) + on_credit > ceiling:
            raise SaleError(
                f"This sale would take {customer.name} over their credit limit. Nothing was saved."
            )
        due_date = timezone.localdate() + timedelta(days=customer.credit_days)

    prepared_lines = []
    total_units = 0

    for entry in basket:
        quantity = entry["quantity"]
        price = Decimal(entry["price"])

        # Re-check everything now: this is the check that counts.
        item = InventoryItem.objects.filter(pk=entry["item_id"]).first()
        if item is None:
            raise SaleError("An item in this sale no longer exists. Nothing was saved.")
        if not item.is_active:
            raise SaleError(f"{item.name} is not available for sale. Nothing was saved.")
        if price < item.min_price:
            raise SaleError(f"The price for {item.name} is below the allowed minimum. Nothing was saved.")

        # Take the stock off, only if enough is left.
        taken = InventoryItem.objects.filter(
            pk=item.pk,
            stock_quantity__gte=quantity,
        ).update(stock_quantity=F("stock_quantity") - quantity)
        if taken == 0:
            raise SaleError(f"Not enough stock of {item.name}. Nothing was saved.")

        item.refresh_from_db()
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

    # Every check passed: now write the permanent records.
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

    # Add this sale to today's cash book: only the money paid now counts as cash.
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
    """Raise SaleError if a stock movement is not allowed. Nothing is changed here."""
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
    """Apply a new stock movement and save the record atomically."""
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
        taken = InventoryItem.objects.filter(
            pk=item.pk,
            stock_quantity__gte=movement.quantity,
        ).update(
            stock_quantity=F("stock_quantity") - movement.quantity,
            updated_at=timezone.now(),
        )
        if taken == 0:
            raise SaleError(f"Cannot take off more than is in stock for {item.name}. Nothing was saved.")

    item.refresh_from_db()
    movement.note = note
    movement.stock_after = item.stock_quantity
    movement.created_by = user
    movement.save()
    return movement