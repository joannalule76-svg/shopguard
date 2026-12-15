from decimal import Decimal

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.dateparse import parse_date
from django.views.decorators.http import require_POST

from .forms import AddToBasketForm, ConfirmSaleForm, PaymentForm
from .models import Customer, InventoryItem, Payment, Sale, SaleReversal
from .services import (
    SaleError,
    confirm_sale,
    credit_status,
    record_payment,
    request_sale_reversal,
)


@login_required
def home(request):
    # Admin (owner) goes to the admin panel; staff goes to the sales screen.
    if request.user.is_superuser:
        return redirect("admin:index")
    return redirect("sales_entry")


def build_lines(basket):
    """Turns the saved draft list into lines the screen can show, plus the total."""
    lines = []
    total = Decimal("0.00")
    for index, entry in enumerate(basket):
        item = InventoryItem.objects.filter(pk=entry["item_id"]).first()
        if item is None:
            continue
        price = Decimal(entry["price"])
        line_total = price * entry["quantity"]
        total += line_total
        lines.append({
            "index": index,
            "item": item,
            "quantity": entry["quantity"],
            "price": price,
            "line_total": line_total,
        })
    return lines, total


@login_required
def sales_entry(request):
    basket = request.session.get("basket", [])
    form = AddToBasketForm()
    confirm_form = ConfirmSaleForm()

    if request.method == "POST":
        action = request.POST.get("action")

        if action == "add":
            form = AddToBasketForm(request.POST)
            if form.is_valid():
                item = form.cleaned_data["item"]
                quantity = form.cleaned_data["quantity"]
                price = form.cleaned_data["price"]

                # Same item added twice: check the combined quantity too.
                already = sum(e["quantity"] for e in basket if e["item_id"] == item.pk)
                if already + quantity > item.stock_quantity:
                    messages.error(request, f"Not enough stock of {item.name} for that quantity.")
                else:
                    basket.append({
                        "item_id": item.pk,
                        "quantity": quantity,
                        "price": str(price),
                    })
                    request.session["basket"] = basket
                return redirect("sales_entry")

        elif action == "remove":
            try:
                basket.pop(int(request.POST.get("index", "")))
                request.session["basket"] = basket
            except (ValueError, IndexError):
                pass
            return redirect("sales_entry")

        elif action == "clear":
            request.session["basket"] = []
            return redirect("sales_entry")

        elif action == "confirm":
            confirm_form = ConfirmSaleForm(request.POST)
            if confirm_form.is_valid():
                try:
                    sale = confirm_sale(
                        request.user,
                        basket,
                        customer=confirm_form.cleaned_data["customer"],
                        amount_paid=confirm_form.cleaned_data["amount_paid"],
                        customer_name=confirm_form.cleaned_data.get("customer_name") or "",
                    )
                except SaleError as error:
                    messages.error(request, str(error))
                else:
                    request.session["basket"] = []
                    messages.success(
                        request,
                        f"Sale #{sale.pk} recorded. Total: {sale.total_amount}",
                    )
                    return redirect("sales_entry")

    lines, total = build_lines(basket)
    return render(request, "inventory/sales_entry.html", {
        "form": form,
        "confirm_form": confirm_form,
        "lines": lines,
        "total": total,
    })


@login_required
def receive_payment(request):
    # The balances page links here with ?customer=<id> to pre-select who is paying.
    form = PaymentForm(initial={"customer": request.GET.get("customer")})
    if request.method == "POST":
        form = PaymentForm(request.POST)
        if form.is_valid():
            customer = form.cleaned_data["customer"]
            try:
                payment = record_payment(request.user, customer, form.cleaned_data["amount"])
            except SaleError as error:
                messages.error(request, str(error))
            else:
                owed, _ = credit_status(customer)
                messages.success(
                    request,
                    f"Payment of {payment.amount} received from {customer.name}. Still owes: {owed}",
                )
                return redirect("customer_balances")
    return render(request, "inventory/receive_payment.html", {"form": form})


@login_required
def customer_balances(request):
    rows = []

    # Inactive customers remain visible if they still owe money.
    for customer in Customer.objects.order_by("name"):
        owed, overdue = credit_status(customer)

        if owed > 0 or (customer.is_active and customer.credit_limit > 0):
            available = (
                max(customer.credit_limit - owed, Decimal("0.00"))
                if customer.is_active
                else Decimal("0.00")
            )
            rows.append({
                "customer": customer,
                "owed": owed,
                "overdue": overdue,
                "available": available,
            })

    # Overdue first, then the biggest debts.
    rows.sort(key=lambda row: (row["overdue"], row["owed"]), reverse=True)
    return render(request, "inventory/customer_balances.html", {
        "rows": rows,
        "total_owed": sum((row["owed"] for row in rows), Decimal("0.00")),
        "total_overdue": sum((row["overdue"] for row in rows), Decimal("0.00")),
    })


@login_required
def todays_sales(request):
    """Show the logged-in shopkeeper's sales, payments and approved reversals for today."""
    today = timezone.localdate()

    sales = (
        Sale.objects.filter(cashier=request.user, timestamp__date=today)
        .select_related("customer")
        .prefetch_related("lines__item", "lines__reversals")
        .order_by("-timestamp")
    )
    payments = (
        Payment.objects.filter(received_by=request.user, timestamp__date=today)
        .select_related("customer")
        .order_by("-timestamp")
    )
    reversals = (
        SaleReversal.objects.filter(
            sale_line__sale__cashier=request.user,
            status=SaleReversal.ACCEPTED,
            decided_at__date=today,
        )
        .select_related("sale_line__sale", "sale_line__item", "reversed_by")
        .order_by("-decided_at")
    )

    sale_rows = []
    sales_value = Decimal("0.00")
    cash_from_sales = Decimal("0.00")
    credit_given = Decimal("0.00")

    for sale in sales:
        if sale.customer:
            who = sale.customer.name
        else:
            who = sale.customer_name or "Walk-in"

        line_rows = []
        accepted_value = Decimal("0.00")
        accepted_credit = Decimal("0.00")

        for line in sale.lines.all():
            line_reversals = list(line.reversals.all())
            accepted_for_line = [
                reversal for reversal in line_reversals
                if reversal.status == SaleReversal.ACCEPTED
            ]
            accepted_value += sum(
                (reversal.sale_line.line_total for reversal in accepted_for_line),
                Decimal("0.00"),
            )
            accepted_credit += sum(
                (reversal.credit_cancelled for reversal in accepted_for_line),
                Decimal("0.00"),
            )

            active_reversal = next(
                (
                    reversal for reversal in line_reversals
                    if reversal.status in (
                        SaleReversal.PENDING,
                        SaleReversal.ACCEPTED,
                    )
                ),
                None,
            )
            if active_reversal is None:
                active_reversal = next(
                    (
                        reversal for reversal in reversed(line_reversals)
                        if reversal.status == SaleReversal.REJECTED
                    ),
                    None,
                )

            line_rows.append({
                "line": line,
                "reversal": active_reversal,
                "is_reversed": bool(accepted_for_line),
            })

        net_total = max(sale.total_amount - accepted_value, Decimal("0.00"))
        net_credit = max(sale.amount_on_credit - accepted_credit, Decimal("0.00"))

        sales_value += net_total
        cash_from_sales += sale.total_amount - sale.amount_on_credit
        credit_given += sale.amount_on_credit

        sale_rows.append({
            "sale": sale,
            "who": who,
            "lines": line_rows,
            "net_total": net_total,
            "net_credit": net_credit,
            "paid_now": sale.total_amount - sale.amount_on_credit,
        })

    payment_rows = []
    repayments = Decimal("0.00")
    for payment in payments:
        repayments += payment.amount
        owed_now, _ = credit_status(payment.customer)
        payment_rows.append({
            "payment": payment,
            "who": payment.customer.name,
            "owed_now": owed_now,
        })

    reversal_rows = []
    reversal_cash_refunded = Decimal("0.00")
    reversal_credit_cancelled = Decimal("0.00")
    for reversal in reversals:
        reversal_cash_refunded += reversal.cash_refunded
        reversal_credit_cancelled += reversal.credit_cancelled
        reversal_rows.append({
            "reversal": reversal,
            "sale": reversal.sale_line.sale,
            "line": reversal.sale_line,
        })

    total_cash_in = cash_from_sales + repayments - reversal_cash_refunded

    return render(request, "inventory/todays_sales.html", {
        "today": today,
        "sale_rows": sale_rows,
        "payment_rows": payment_rows,
        "reversal_rows": reversal_rows,
        "sales_value": sales_value,
        "cash_from_sales": cash_from_sales,
        "repayments": repayments,
        "reversal_cash_refunded": reversal_cash_refunded,
        "reversal_credit_cancelled": reversal_credit_cancelled,
        "total_cash_in": total_cash_in,
        "credit_given": credit_given,
    })


@login_required
def my_sales(request):
    """Show all sales made by the logged-in shopkeeper, with optional date filters."""
    start_text = request.GET.get("start", "").strip()
    end_text = request.GET.get("end", "").strip()
    start_date = parse_date(start_text) if start_text else None
    end_date = parse_date(end_text) if end_text else None

    if start_text and start_date is None:
        messages.error(request, "The start date is invalid.")
    if end_text and end_date is None:
        messages.error(request, "The end date is invalid.")

    if start_date and end_date and start_date > end_date:
        messages.error(request, "The start date must be on or before the end date.")
        start_date = None
        end_date = None

    sales = (
        Sale.objects.filter(cashier=request.user)
        .select_related("customer")
        .prefetch_related("lines__item", "lines__reversals")
        .order_by("-timestamp", "-pk")
    )
    if start_date:
        sales = sales.filter(timestamp__date__gte=start_date)
    if end_date:
        sales = sales.filter(timestamp__date__lte=end_date)

    sale_rows = []
    for sale in sales:
        if sale.customer:
            who = sale.customer.name
        else:
            who = sale.customer_name or "Walk-in"

        line_rows = []
        for line in sale.lines.all():
            reversal_records = list(line.reversals.all())
            live_reversal = next(
                (
                    reversal for reversal in reversal_records
                    if reversal.status in (
                        SaleReversal.PENDING,
                        SaleReversal.ACCEPTED,
                    )
                ),
                None,
            )
            line_rows.append({
                "line": line,
                "live_reversal": live_reversal,
                "previous_reversals": reversal_records,
            })

        sale_rows.append({
            "sale": sale,
            "who": who,
            "line_rows": line_rows,
        })

    return render(request, "inventory/my_sales.html", {
        "sale_rows": sale_rows,
        "start_date": start_date,
        "end_date": end_date,
    })


@login_required
@require_POST
def request_reversal(request, sale_line_id):
    """Submit a reversal request for one of the logged-in shopkeeper's sale lines."""
    try:
        reversal = request_sale_reversal(
            request.user,
            sale_line_id,
            request.POST.get("reason", ""),
        )
    except SaleError as error:
        messages.error(request, str(error))
    else:
        messages.success(
            request,
            f"Reversal request for sale item #{reversal.sale_line_id} sent to the owner.",
        )
    return redirect("my_sales")


@login_required
def invoice(request, sale_id):
    """A printable invoice for a credit sale. Read-only."""
    sale = get_object_or_404(
        Sale.objects.select_related("customer", "cashier"),
        pk=sale_id,
    )

    # The owner may open any invoice. A shopkeeper may open only their own sales from today.
    if not request.user.is_superuser:
        if (
            sale.cashier_id != request.user.pk
            or timezone.localtime(sale.timestamp).date() != timezone.localdate()
        ):
            raise Http404("No invoice found.")

    if sale.amount_on_credit <= 0 or sale.customer is None:
        raise Http404("This sale has no credit, so it has no invoice.")

    owed_now, _ = credit_status(sale.customer)
    return render(request, "inventory/invoice.html", {
        "sale": sale,
        "customer": sale.customer,
        "lines": list(sale.lines.select_related("item")),
        "paid_now": sale.total_amount - sale.amount_on_credit,
        "owed_now": owed_now,
        "served_by": sale.cashier.get_full_name() or sale.cashier.get_username(),
        "shop_name": settings.SHOP_NAME,
        "shop_phone": settings.SHOP_PHONE,
    })


@login_required
def receipt(request, sale_id):
    """A printable receipt for a sale paid in full. Read-only."""
    sale = get_object_or_404(
        Sale.objects.select_related("customer", "cashier"),
        pk=sale_id,
    )

    # The owner may open any receipt. A shopkeeper may open only their own sales from today.
    if not request.user.is_superuser:
        if (
            sale.cashier_id != request.user.pk
            or timezone.localtime(sale.timestamp).date() != timezone.localdate()
        ):
            raise Http404("No receipt found.")

    if sale.amount_on_credit > 0:
        raise Http404("This sale has credit, so it has an invoice, not a receipt.")

    if sale.customer:
        who = sale.customer.name
    else:
        who = sale.customer_name or "Walk-in"

    return render(request, "inventory/receipt.html", {
        "sale": sale,
        "who": who,
        "lines": list(sale.lines.select_related("item")),
        "served_by": sale.cashier.get_full_name() or sale.cashier.get_username(),
        "shop_name": settings.SHOP_NAME,
        "shop_phone": settings.SHOP_PHONE,
    })


@login_required
def payment_receipt(request, payment_id):
    """A printable receipt for money received from a customer. Read-only."""
    payment = get_object_or_404(
        Payment.objects.select_related("customer", "received_by"),
        pk=payment_id,
    )

    # The owner may open any receipt. A shopkeeper may open only payments they received today.
    if not request.user.is_superuser:
        if (
            payment.received_by_id != request.user.pk
            or timezone.localtime(payment.timestamp).date() != timezone.localdate()
        ):
            raise Http404("No receipt found.")

    owed_now, _ = credit_status(payment.customer)
    return render(request, "inventory/payment_receipt.html", {
        "payment": payment,
        "customer": payment.customer,
        "owed_now": owed_now,
        "received_by": payment.received_by.get_full_name()
        or payment.received_by.get_username(),
        "shop_name": settings.SHOP_NAME,
        "shop_phone": settings.SHOP_PHONE,
    })