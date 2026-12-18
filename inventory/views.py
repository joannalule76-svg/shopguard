from decimal import Decimal

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db.models import Q, Sum
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.dateparse import parse_date
from django.views.decorators.http import require_POST

from .forms import AddToBasketForm, ConfirmSaleForm, ExpenseForm, PaymentForm
from .branding import get_shop_branding
from .models import (
    Customer,
    Expense,
    InventoryItem,
    Payment,
    PaymentCorrection,
    Quotation,
    Sale,
    SaleReversal,
    StockCount,
)
from .services import (
    SaleError,
    confirm_sale,
    create_quotation,
    credit_status,
    items_to_count,
    record_expense,
    record_payment,
    record_stock_count,
    request_payment_correction,
    request_sale_reversal,
    unpaid_credit_sales,
)


@login_required
def home(request):
    # Admin (owner) goes to the admin panel; staff goes to the sales screen.
    if request.user.is_superuser:
        return redirect("admin:index")
    return redirect("sales_entry")


def current_correction(payment):
    """The void request that matters for a payment: pending or accepted, else the latest rejected."""
    requests = sorted(payment.correction_requests.all(), key=lambda c: c.pk)
    for correction in requests:
        if correction.status != PaymentCorrection.REJECTED:
            return correction
    return requests[-1] if requests else None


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

        elif action == "quote":
            # Prices on paper only. The basket stays, so it can still be sold.
            confirm_form = ConfirmSaleForm(request.POST)
            if confirm_form.is_valid():
                try:
                    quotation = create_quotation(
                        request.user,
                        basket,
                        customer=confirm_form.cleaned_data["customer"],
                        customer_name=confirm_form.cleaned_data.get("customer_name") or "",
                    )
                except SaleError as error:
                    messages.error(request, str(error))
                else:
                    return redirect("quotation", quotation_id=quotation.pk)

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
    search_query = request.GET.get("q", "").strip()
    stock_items = InventoryItem.objects.filter(
        is_active=True,
        stock_quantity__gt=0,
    )
    if search_query:
        stock_items = stock_items.filter(
            Q(sku__icontains=search_query) | Q(name__icontains=search_query)
        )

    return render(request, "inventory/sales_entry.html", {
        "form": form,
        "confirm_form": confirm_form,
        "lines": lines,
        "total": total,
        "stock_items": stock_items.order_by("name", "sku")[:25],
        "search_query": search_query,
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
def expenses(request):
    """Record money spent, and see today's expenses."""
    form = ExpenseForm()
    if request.method == "POST":
        form = ExpenseForm(request.POST)
        if form.is_valid():
            try:
                expense = record_expense(
                    request.user,
                    form.cleaned_data["amount"],
                    form.cleaned_data["reason"],
                )
            except SaleError as error:
                messages.error(request, str(error))
            else:
                messages.success(request, f"Expense of {expense.amount} recorded.")
                return redirect("expenses")

    todays = Expense.objects.filter(
        recorded_by=request.user,
        timestamp__date=timezone.localdate(),
    ).order_by("-timestamp", "-pk")
    total = sum((e.amount for e in todays if e.voided_at is None), Decimal("0.00"))
    return render(request, "inventory/expenses.html", {
        "form": form,
        "expenses": todays,
        "total": total,
    })


@login_required
def shift_count(request):
    """Blind count: the shopkeeper never sees what the system expects."""
    rows = [{"item": item, "text": "", "bad": False} for item in items_to_count()]
    kind = request.POST.get("kind", "")
    note = request.POST.get("note", "")

    if request.method == "POST":
        counts = {}
        for row in rows:
            row["text"] = request.POST.get(f"count-{row['item'].pk}", "").strip()
            text = row["text"]
            if text.isascii() and text.isdigit() and len(text) <= 9:
                counts[row["item"].pk] = int(text)
            else:
                row["bad"] = True
        try:
            record_stock_count(request.user, kind, counts, note)
        except SaleError as error:
            messages.error(request, str(error))
        else:
            messages.success(request, "Your count was saved and sent to the owner.")
            return redirect("shift_count")

    recent = StockCount.objects.filter(
        counted_by=request.user,
        timestamp__date=timezone.localdate(),
    ).order_by("-timestamp", "-pk")
    return render(request, "inventory/shift_count.html", {
        "rows": rows,
        "kinds": StockCount.KIND_CHOICES,
        "kind": kind,
        "note": note,
        "recent": recent,
    })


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


def money(amount):
    """5000.00 becomes 'UGX 5,000' for messages sent to customers."""
    if amount == amount.to_integral_value():
        return f"UGX {amount:,.0f}"
    return f"UGX {amount:,.2f}"


def reminder_message(customer, owed, overdue, oldest_due):
    """The text the owner copies into SMS or WhatsApp."""
    brand = get_shop_branding()
    lines = [f"Hello {customer.name}, this is a reminder from {brand['shop_name']}."]
    lines.append(f"You owe us {money(owed)}.")
    if overdue > 0:
        lines.append(f"{money(overdue)} is overdue, the oldest since {oldest_due:%d %b %Y}. Please pay soon.")
    elif oldest_due:
        lines.append(f"Please pay by {oldest_due:%d %b %Y}.")
    if brand["shop_phone"]:
        lines.append(f"Call us on {brand['shop_phone']}.")
    lines.append("Thank you.")
    return " ".join(lines)


@login_required
def debt_report(request):
    """Owner only: who owes what, who is overdue, and a reminder for each."""
    if not request.user.is_superuser:
        raise PermissionDenied

    today = timezone.localdate()
    only_overdue = request.GET.get("show") == "overdue"
    rows = []
    for customer in Customer.objects.order_by("name"):
        unpaid = unpaid_credit_sales(customer)
        if not unpaid:
            continue
        owed = sum((amount for _, amount in unpaid), Decimal("0.00"))
        late = [(s, a) for s, a in unpaid if s.due_date and s.due_date < today]
        overdue = sum((amount for _, amount in late), Decimal("0.00"))
        if only_overdue and not overdue:
            continue

        # For late customers show the oldest late date, otherwise the next date due.
        dates = [s.due_date for s, _ in (late or unpaid) if s.due_date]
        oldest_due = min(dates) if dates else None
        rows.append({
            "customer": customer,
            "owed": owed,
            "overdue": overdue,
            "due_date": oldest_due,
            "days_late": (today - oldest_due).days if late else 0,
            "message": reminder_message(customer, owed, overdue, oldest_due),
        })

    # The longest overdue first, then the biggest debts.
    rows.sort(key=lambda row: (row["days_late"], row["owed"]), reverse=True)
    return render(request, "inventory/debt_report.html", {
        "rows": rows,
        "only_overdue": only_overdue,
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
        .prefetch_related("correction_requests")
        .order_by("-timestamp")
    )
    voided_payments = (
        PaymentCorrection.objects.filter(
            payment__received_by=request.user,
            status=PaymentCorrection.ACCEPTED,
            decided_at__date=today,
        )
        .aggregate(t=Sum("amount_reversed"))["t"]
        or Decimal("0.00")
    )
    spent = (
        Expense.objects.filter(recorded_by=request.user, timestamp__date=today)
        .aggregate(t=Sum("amount"))["t"]
        or Decimal("0.00")
    )
    voided_expenses = (
        Expense.objects.filter(recorded_by=request.user, voided_at__date=today)
        .aggregate(t=Sum("amount"))["t"]
        or Decimal("0.00")
    )
    net_expenses = spent - voided_expenses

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
            "correction": current_correction(payment),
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

    total_cash_in = (
        cash_from_sales + repayments - reversal_cash_refunded - voided_payments
        - net_expenses
    )

    return render(request, "inventory/todays_sales.html", {
        "today": today,
        "sale_rows": sale_rows,
        "payment_rows": payment_rows,
        "reversal_rows": reversal_rows,
        "sales_value": sales_value,
        "cash_from_sales": cash_from_sales,
        "repayments": repayments,
        "voided_payments": voided_payments,
        "net_expenses": net_expenses,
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
def my_payments(request):
    """All payments received by the logged-in shopkeeper, with optional date filters."""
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

    payments = (
        Payment.objects.filter(received_by=request.user)
        .select_related("customer")
        .prefetch_related("correction_requests")
        .order_by("-timestamp", "-pk")
    )
    if start_date:
        payments = payments.filter(timestamp__date__gte=start_date)
    if end_date:
        payments = payments.filter(timestamp__date__lte=end_date)

    rows = [
        {
            "payment": payment,
            "correction": current_correction(payment),
        }
        for payment in payments
    ]
    return render(request, "inventory/my_payments.html", {
        "rows": rows,
        "start_date": start_date,
        "end_date": end_date,
    })


@login_required
@require_POST
def request_void(request, payment_id):
    """Send the owner a request to void one of the shopkeeper's payments."""
    try:
        correction = request_payment_correction(
            request.user,
            payment_id,
            request.POST.get("reason", ""),
        )
    except SaleError as error:
        messages.error(request, str(error))
    else:
        messages.success(
            request,
            f"Void request for payment #{correction.payment_id} sent to the owner.",
        )
    return redirect("my_payments")


def is_reprint(timestamp):
    """A paper printed after the day it happened is stamped REPRINT."""
    return timezone.localtime(timestamp).date() != timezone.localdate()


def lines_with_returns(sale):
    """The sale's lines, marking returned ones, plus what was returned."""
    lines = list(sale.lines.select_related("item").prefetch_related("reversals"))
    returned = credit_cancelled = Decimal("0.00")
    for line in lines:
        accepted = [r for r in line.reversals.all() if r.status == SaleReversal.ACCEPTED]
        line.is_returned = bool(accepted)
        if accepted:
            returned += line.line_total
            credit_cancelled += accepted[0].credit_cancelled
    return lines, returned, credit_cancelled


def staff_name(user):
    return user.get_full_name() or user.get_username()


def get_own_sale(request, sale_id):
    """The owner may open any sale. A shopkeeper may open only their own."""
    sales = Sale.objects.select_related("customer", "cashier")
    if not request.user.is_superuser:
        sales = sales.filter(cashier=request.user)
    return get_object_or_404(sales, pk=sale_id)


@login_required
def invoice(request, sale_id):
    """A printable invoice for a credit sale. Read-only."""
    sale = get_own_sale(request, sale_id)
    if sale.amount_on_credit <= 0 or sale.customer is None:
        raise Http404("This sale has no credit, so it has no invoice.")

    lines, returned, credit_cancelled = lines_with_returns(sale)
    owed_now, _ = credit_status(sale.customer)
    return render(request, "inventory/invoice.html", {
        "sale": sale,
        "customer": sale.customer,
        "lines": lines,
        "returned": returned,
        "credit_cancelled": credit_cancelled,
        "reprint": is_reprint(sale.timestamp),
        "paid_now": sale.total_amount - sale.amount_on_credit,
        "owed_now": owed_now,
        "served_by": staff_name(sale.cashier),
        **get_shop_branding(),
    })


@login_required
def receipt(request, sale_id):
    """A printable receipt for a sale paid in full. Read-only."""
    sale = get_own_sale(request, sale_id)
    if sale.amount_on_credit > 0:
        raise Http404("This sale has credit, so it has an invoice, not a receipt.")

    lines, returned, _ = lines_with_returns(sale)
    return render(request, "inventory/receipt.html", {
        "sale": sale,
        "who": sale.customer.name if sale.customer else sale.customer_name or "Walk-in",
        "lines": lines,
        "returned": returned,
        "net_paid": sale.total_amount - returned,
        "reprint": is_reprint(sale.timestamp),
        "served_by": staff_name(sale.cashier),
        **get_shop_branding(),
    })


@login_required
def combined_receipt(request):
    """One paper for several ticked sales of the same customer. Read-only."""
    ids = request.GET.getlist("sale")
    if not ids:
        messages.error(request, "Tick at least one sale first.")
        return redirect("my_sales")
    if len(ids) > 50 or not all(i.isascii() and i.isdigit() and len(i) <= 12 for i in ids):
        messages.error(request, "Choose up to 50 sales.")
        return redirect("my_sales")

    sales = [get_own_sale(request, i) for i in sorted({int(i) for i in ids})]
    if len({sale.customer_id for sale in sales}) > 1:
        messages.error(
            request,
            "One receipt is for one customer. Tick sales of the same customer, or walk-in sales only.",
        )
        return redirect("my_sales")

    total = returned = credit = Decimal("0.00")
    blocks = []
    for sale in sales:
        lines, sale_returned, credit_cancelled = lines_with_returns(sale)
        total += sale.total_amount
        returned += sale_returned
        credit += sale.amount_on_credit - credit_cancelled
        blocks.append({"sale": sale, "lines": lines})

    customer = sales[0].customer
    if customer:
        who = customer.name
        owed_now, _ = credit_status(customer)
    else:
        names = dict.fromkeys(s.customer_name for s in sales if s.customer_name)
        who = ", ".join(names) or "Walk-in"
        owed_now = None

    return render(request, "inventory/combined_receipt.html", {
        "blocks": blocks,
        "who": who,
        "total": total,
        "returned": returned,
        "net_total": total - returned,
        "credit": credit,
        "paid": total - returned - credit,
        "owed_now": owed_now,
        "reprint": any(is_reprint(sale.timestamp) for sale in sales),
        "served_by": staff_name(request.user),
        **get_shop_branding(),
    })


@login_required
def quotation(request, quotation_id):
    """The printable pro forma invoice."""
    quotations = Quotation.objects.select_related("customer", "created_by")
    if not request.user.is_superuser:
        quotations = quotations.filter(created_by=request.user)
    paper = get_object_or_404(quotations, pk=quotation_id)
    return render(request, "inventory/quotation.html", {
        "quotation": paper,
        "who": paper.customer.name if paper.customer else paper.customer_name or "Walk-in",
        "lines": paper.lines.select_related("item").order_by("pk"),
        "served_by": staff_name(paper.created_by),
        **get_shop_branding(),
    })


@login_required
def payment_receipt(request, payment_id):
    """A printable receipt for money received from a customer. Read-only."""
    payment = get_object_or_404(
        Payment.objects.select_related("customer", "received_by"),
        pk=payment_id,
    )

    # The owner may open any receipt. A shopkeeper may open only payments they received.
    if not request.user.is_superuser and payment.received_by_id != request.user.pk:
        raise Http404("No receipt found.")

    owed_now, _ = credit_status(payment.customer)
    return render(request, "inventory/payment_receipt.html", {
        "payment": payment,
        "reprint": is_reprint(payment.timestamp),
        "customer": payment.customer,
        "owed_now": owed_now,
        "is_voided": payment.correction_requests.filter(
            status=PaymentCorrection.ACCEPTED
        ).exists(),
        "received_by": payment.received_by.get_full_name()
        or payment.received_by.get_username(),
        **get_shop_branding(),
    })