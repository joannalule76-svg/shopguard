"""Owner-only reports: profit, bargaining and stock-vs-shelf. Nothing here changes data."""
from decimal import Decimal
from functools import wraps

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.shortcuts import render
from django.utils import timezone
from django.utils.dateparse import parse_date

from .models import Expense, InventoryItem, SaleLine, SaleReversal

ZERO = Decimal("0.00")


def owner_only(view):
    @wraps(view)
    @login_required
    def wrapper(request, *args, **kwargs):
        if not request.user.is_superuser:
            raise PermissionDenied
        return view(request, *args, **kwargs)
    return wrapper


def read_date(request, name, default):
    """A date from the address bar, or the default if it is missing or not a real date."""
    text = request.GET.get(name, "").strip()
    if not text:
        return default
    try:
        value = parse_date(text)
    except ValueError:
        value = None
    if value is None:
        messages.error(request, f"The {name} date is invalid.")
        return default
    return value


@owner_only
def profit_report(request):
    today = timezone.localdate()
    start = read_date(request, "start", today.replace(day=1))
    end = read_date(request, "end", today)

    reversed_ids = SaleReversal.objects.filter(
        status=SaleReversal.ACCEPTED
    ).values("sale_line_id")
    lines = (
        SaleLine.objects.filter(
            sale__timestamp__date__gte=start,
            sale__timestamp__date__lte=end,
        )
        .exclude(pk__in=reversed_ids)
        .select_related("item", "sale__cashier")
        .order_by("-sale__timestamp", "-pk")
    )

    items = {}
    sellers = {}
    bargains = []
    sales_total = cost_total = discount_total = ZERO

    for line in lines:
        cost = line.unit_cost_price * line.quantity
        profit = line.line_total - cost
        sales_total += line.line_total
        cost_total += cost

        row = items.setdefault(line.item_id, {
            "item": line.item, "quantity": 0, "sales": ZERO, "cost": ZERO, "profit": ZERO,
        })
        row["quantity"] += line.quantity
        row["sales"] += line.line_total
        row["cost"] += cost
        row["profit"] += profit

        # Bargaining: sold below the listed price.
        discount = (line.unit_price_listed - line.unit_price_charged) * line.quantity
        if discount > 0:
            discount_total += discount
            name = line.sale.cashier.get_username()
            seller = sellers.setdefault(name, {"name": name, "count": 0, "discount": ZERO})
            seller["count"] += 1
            seller["discount"] += discount
            bargains.append({"line": line, "discount": discount, "profit": profit})

    spending = list(
        Expense.objects.filter(
            timestamp__date__gte=start,
            timestamp__date__lte=end,
            voided_at__isnull=True,
        )
        .select_related("recorded_by")
        .order_by("-timestamp", "-pk")
    )
    expense_total = sum((e.amount for e in spending), ZERO)

    return render(request, "inventory/profit_report.html", {
        "expenses": spending,
        "expense_total": expense_total,
        "net_profit": sales_total - cost_total - expense_total,
        "start": start,
        "end": end,
        "sales_total": sales_total,
        "cost_total": cost_total,
        "profit_total": sales_total - cost_total,
        "discount_total": discount_total,
        "items": sorted(items.values(), key=lambda r: r["profit"], reverse=True),
        "sellers": sorted(sellers.values(), key=lambda r: r["discount"], reverse=True),
        "bargains": bargains,
    })


@owner_only
def stock_check(request):
    """Compare what the system says is in stock with what is counted on the shelf."""
    rows = []
    counted = missing = extra = 0
    missing_value = extra_value = ZERO

    for item in InventoryItem.objects.order_by("name"):
        # Stopped items only matter if some are still supposed to be on the shelf.
        if not item.is_active and item.stock_quantity == 0:
            continue
        text = request.POST.get(f"count-{item.pk}", "").strip()
        row = {"item": item, "text": text, "difference": None, "value": None, "bad": False}

        if text:
            if text.isascii() and text.isdigit() and len(text) <= 9:
                difference = int(text) - item.stock_quantity
                value = abs(difference) * item.cost_price
                row["difference"] = difference
                row["value"] = value
                counted += 1
                if difference < 0:
                    missing += -difference
                    missing_value += value
                elif difference > 0:
                    extra += difference
                    extra_value += value
            else:
                row["bad"] = True
        rows.append(row)

    return render(request, "inventory/stock_check.html", {
        "rows": rows,
        "compared": request.method == "POST",
        "counted": counted,
        "missing": missing,
        "missing_value": missing_value,
        "extra": extra,
        "extra_value": extra_value,
        "now": timezone.localtime(),
    })
