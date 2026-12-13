from django import forms
from django.contrib import admin
from django.db.models import Sum
from django.utils import timezone
from django.utils.html import format_html, format_html_join

from .models import (
    CreditApproval, Customer, DailyBalance, InventoryItem, Payment, Sale, SaleLine, SaleReversal,
    StockMovement,
)
from .services import SaleError, apply_stock_movement, check_stock_movement


@admin.register(InventoryItem)
class InventoryItemAdmin(admin.ModelAdmin):
    list_display = ("sku", "name", "selling_price", "stock_quantity", "is_active")
    search_fields = ("sku", "name")

    def get_readonly_fields(self, request, obj=None):
        # Stock on an existing item changes only through sales and Stock movements.
        # A brand-new item can be given its starting stock once.
        if obj is not None:
            return ("stock_quantity",)
        return ()


@admin.register(Customer)
class CustomerAdmin(admin.ModelAdmin):
    list_display = ("name", "phone", "credit_limit", "credit_days", "is_active")
    search_fields = ("name", "phone")
    list_filter = ("is_active",)


class SaleLineInline(admin.TabularInline):
    model = SaleLine
    extra = 0
    readonly_fields = ("item", "quantity", "unit_price_listed",
                       "unit_price_charged", "unit_cost_price",
                       "line_total", "closing_stock")
    can_delete = False


@admin.register(Sale)
class SaleAdmin(admin.ModelAdmin):
    list_display = ("id", "timestamp", "cashier", "customer", "customer_name",
                    "total_amount", "amount_on_credit", "due_date")
    list_filter = ("cashier", "timestamp")
    search_fields = ("customer_name", "customer__name")
    readonly_fields = ("cashier", "timestamp", "customer", "customer_name",
                       "total_amount", "amount_on_credit", "due_date")
    inlines = [SaleLineInline]

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(DailyBalance)
class DailyBalanceAdmin(admin.ModelAdmin):
    list_display = ("date", "total_cash", "credit_given", "repayments_received",
                    "total_items_sold", "transaction_count")
    readonly_fields = ("date", "total_cash", "credit_given", "repayments_received",
                       "total_items_sold", "transaction_count", "updated_at",
                       "items_sold_summary", "every_sale_line")
    fields = ("date", "total_cash", "credit_given", "repayments_received",
              "total_items_sold", "transaction_count", "updated_at",
              "items_sold_summary", "every_sale_line")

    @admin.display(description="Items sold, grouped")
    def items_sold_summary(self, obj):
        """One row per item: how much of it was sold on this day (reversed sales left out)."""
        rows = list(
            SaleLine.objects.filter(sale__timestamp__date=obj.date, reversals__isnull=True)
            .values("item__sku", "item__name")
            .annotate(qty=Sum("quantity"), value=Sum("line_total"))
            .order_by("item__name")
        )
        if not rows:
            return "Nothing was sold on this day."
        total_qty = sum(r["qty"] for r in rows)
        total_value = sum(r["value"] for r in rows)
        body = format_html_join(
            "",
            '<tr><td>{}</td><td>{}</td><td style="text-align:right">{}</td>'
            '<td style="text-align:right">{}</td></tr>',
            ((r["item__sku"], r["item__name"], r["qty"], f"{r['value']:.2f}") for r in rows),
        )
        return format_html(
            '<table><tr><th>Item ID</th><th>Item</th><th>Qty sold</th><th>Value</th></tr>'
            '{}<tr><td></td><td><strong>Total</strong></td>'
            '<td style="text-align:right"><strong>{}</strong></td>'
            '<td style="text-align:right"><strong>{}</strong></td></tr></table>',
            body, total_qty, f"{total_value:.2f}",
        )

    @admin.display(description="Every sale, line by line")
    def every_sale_line(self, obj):
        """Each item line of each sale on this day, oldest first. Reversed lines are flagged."""
        lines = (
            SaleLine.objects.filter(sale__timestamp__date=obj.date)
            .select_related("sale", "sale__cashier", "sale__customer", "item")
            .prefetch_related("reversals")
            .order_by("sale__timestamp", "sale_id", "pk")
        )
        rows = []
        for line in lines:
            sale = line.sale
            if sale.customer:
                who = sale.customer.name
            else:
                who = sale.customer_name or "Walk-in"
            rows.append((
                timezone.localtime(sale.timestamp).strftime("%H:%M"),
                f"#{sale.pk}",
                sale.cashier.get_username(),
                who,
                line.item.name,
                line.quantity,
                line.unit_price_charged,
                line.line_total,
                "REVERSED" if len(line.reversals.all()) else "",
            ))
        if not rows:
            return "No sales on this day."
        body = format_html_join(
            "",
            '<tr><td>{}</td><td>{}</td><td>{}</td><td>{}</td><td>{}</td>'
            '<td style="text-align:right">{}</td><td style="text-align:right">{}</td>'
            '<td style="text-align:right">{}</td><td>{}</td></tr>',
            rows,
        )
        return format_html(
            '<table><tr><th>Time</th><th>Sale</th><th>Shopkeeper</th><th>Customer</th>'
            '<th>Item</th><th>Qty</th><th>Price</th><th>Total</th><th></th></tr>{}</table>',
            body,
        )

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(SaleReversal)
class SaleReversalAdmin(admin.ModelAdmin):
    list_display = ("sale_line", "reversed_by", "reason", "timestamp")
    list_filter = ("reversed_by", "timestamp")
    readonly_fields = ("sale_line", "reversed_by", "reason", "timestamp")

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(Payment)
class PaymentAdmin(admin.ModelAdmin):
    list_display = ("id", "customer", "amount", "received_by", "timestamp")
    list_filter = ("received_by", "timestamp")
    search_fields = ("customer__name",)
    readonly_fields = ("customer", "amount", "received_by", "timestamp")

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(CreditApproval)
class CreditApprovalAdmin(admin.ModelAdmin):
    list_display = ("id", "customer", "extra_amount", "created_by", "created_at", "expires_at")
    list_filter = ("created_by", "created_at")
    search_fields = ("customer__name",)
    readonly_fields = ("created_by", "created_at", "expires_at")

    def get_fields(self, request, obj=None):
        # New approval: the owner fills in only the customer and the extra amount
        if obj is None:
            return ("customer", "extra_amount")
        return ("customer", "extra_amount", "created_by", "created_at", "expires_at")

    def save_model(self, request, obj, form, change):
        if not change:
            obj.created_by = request.user
        super().save_model(request, obj, form, change)

    # Once made, an approval can be looked at but never changed or removed
    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


class StockMovementForm(forms.ModelForm):
    class Meta:
        model = StockMovement
        fields = ("item", "kind", "quantity", "new_cost_price", "note")

    def clean(self):
        cleaned = super().clean()
        # Only run the stock rules once the basic fields are valid
        if not self.errors:
            try:
                check_stock_movement(
                    cleaned.get("item"), cleaned.get("kind"), cleaned.get("quantity"),
                    cleaned.get("note"), cleaned.get("new_cost_price"),
                )
            except SaleError as error:
                raise forms.ValidationError(str(error))
        return cleaned


@admin.register(StockMovement)
class StockMovementAdmin(admin.ModelAdmin):
    form = StockMovementForm
    list_display = ("id", "created_at", "item", "kind", "quantity", "stock_after", "new_cost_price", "created_by")
    list_filter = ("kind", "created_by", "created_at")
    search_fields = ("item__name", "item__sku", "note")
    readonly_fields = ("stock_after", "created_by", "created_at")

    def get_fields(self, request, obj=None):
        # New record: the owner fills in only these boxes
        if obj is None:
            return ("item", "kind", "quantity", "new_cost_price", "note")
        return ("item", "kind", "quantity", "new_cost_price", "note",
                "stock_after", "created_by", "created_at")

    def save_model(self, request, obj, form, change):
        if not change:
            # Changes the stock and saves this record together
            apply_stock_movement(request.user, obj)

    # Once made, a stock record can be looked at but never changed or removed
    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False