from django import forms
from django.contrib import admin, messages
from django.db.models import Sum
from django.utils import timezone
from django.utils.html import format_html, format_html_join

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
from .services import (
    SaleError,
    accept_payment_correction,
    accept_sale_reversal,
    apply_stock_movement,
    check_stock_movement,
    reject_payment_correction,
    reject_sale_reversal,
    void_expense,
)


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
    # Adds the "Debt report" button at the top of the customer list.
    change_list_template = "inventory/customer_changelist.html"
    list_display = ("name", "phone", "credit_limit", "credit_days", "is_active")
    search_fields = ("name", "phone")
    list_filter = ("is_active",)


class SaleLineInline(admin.TabularInline):
    model = SaleLine
    extra = 0
    readonly_fields = (
        "item",
        "quantity",
        "unit_price_listed",
        "unit_price_charged",
        "unit_cost_price",
        "line_total",
        "closing_stock",
    )
    can_delete = False


@admin.register(Sale)
class SaleAdmin(admin.ModelAdmin):
    list_display = (
        "id",
        "timestamp",
        "cashier",
        "customer",
        "customer_name",
        "total_amount",
        "amount_on_credit",
        "due_date",
    )
    list_filter = ("cashier", "timestamp")
    search_fields = ("customer_name", "customer__name")
    readonly_fields = (
        "cashier",
        "timestamp",
        "customer",
        "customer_name",
        "total_amount",
        "amount_on_credit",
        "due_date",
    )
    inlines = [SaleLineInline]

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(DailyBalance)
class DailyBalanceAdmin(admin.ModelAdmin):
    # Adds the report buttons at the top of the Daily balances list.
    change_list_template = "inventory/dailybalance_changelist.html"
    list_display = (
        "date",
        "total_cash",
        "credit_given",
        "repayments_received",
        "expenses",
        "cash_expected",
        "total_items_sold",
        "transaction_count",
    )
    readonly_fields = (
        "date",
        "total_cash",
        "credit_given",
        "repayments_received",
        "expenses",
        "cash_expected",
        "total_items_sold",
        "transaction_count",
        "updated_at",
        "items_sold_summary",
        "every_sale_line",
    )
    fields = (
        "date",
        "total_cash",
        "credit_given",
        "repayments_received",
        "expenses",
        "cash_expected",
        "total_items_sold",
        "transaction_count",
        "updated_at",
        "items_sold_summary",
        "every_sale_line",
    )

    @admin.display(description="Cash expected (sales cash + repayments - expenses)")
    def cash_expected(self, obj):
        return obj.total_cash + obj.repayments_received - obj.expenses

    @admin.display(description="Items sold, grouped")
    def items_sold_summary(self, obj):
        """One row per item: how much of it was sold on this day."""
        # Lines with accepted reversals should not count as sold.
        accepted_line_ids = SaleReversal.objects.filter(
            status=SaleReversal.ACCEPTED,
            sale_line__sale__timestamp__date=obj.date,
        ).values_list("sale_line_id", flat=True)
        rows = list(
            SaleLine.objects.filter(sale__timestamp__date=obj.date)
            .exclude(pk__in=accepted_line_ids)
            .values("item__sku", "item__name")
            .annotate(qty=Sum("quantity"), value=Sum("line_total"))
            .order_by("item__name")
        )

        if not rows:
            return "Nothing was sold on this day."

        total_qty = sum(row["qty"] for row in rows)
        total_value = sum(row["value"] for row in rows)
        body = format_html_join(
            "",
            '<tr><td>{}</td><td>{}</td><td style="text-align:right">{}</td>'
            '<td style="text-align:right">{}</td></tr>',
            (
                (
                    row["item__sku"],
                    row["item__name"],
                    row["qty"],
                    f"{row['value']:.2f}",
                )
                for row in rows
            ),
        )
        return format_html(
            '<table><tr><th>Item ID</th><th>Item</th><th>Qty sold</th><th>Value</th></tr>'
            '{}<tr><td></td><td><strong>Total</strong></td>'
            '<td style="text-align:right"><strong>{}</strong></td>'
            '<td style="text-align:right"><strong>{}</strong></td></tr></table>',
            body,
            total_qty,
            f"{total_value:.2f}",
        )

    @admin.display(description="Every sale, line by line")
    def every_sale_line(self, obj):
        """Each item line of each sale on this day, oldest first."""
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

            accepted = any(
                reversal.status == SaleReversal.ACCEPTED
                for reversal in line.reversals.all()
            )
            rows.append((
                timezone.localtime(sale.timestamp).strftime("%H:%M"),
                f"#{sale.pk}",
                sale.cashier.get_username(),
                who,
                line.item.name,
                line.quantity,
                line.unit_price_charged,
                line.line_total,
                "REVERSED" if accepted else "",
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
    list_display = (
        "sale_line",
        "reversed_by",
        "reason",
        "timestamp",
        "status",
        "decided_by",
        "decided_at",
        "cash_refunded",
        "credit_cancelled",
    )
    list_filter = ("status", "reversed_by", "decided_by", "timestamp")
    search_fields = (
        "reason",
        "sale_line__sale__id",
        "sale_line__item__name",
        "sale_line__item__sku",
    )
    readonly_fields = (
        "sale_line",
        "reversed_by",
        "reason",
        "timestamp",
        "status",
        "decided_by",
        "decided_at",
        "cash_refunded",
        "credit_cancelled",
    )
    actions = ("accept_selected", "reject_selected")

    @admin.action(description="Accept selected pending reversal requests")
    def accept_selected(self, request, queryset):
        accepted_count = 0
        skipped_count = 0

        for reversal in queryset:
            if reversal.status != SaleReversal.PENDING:
                skipped_count += 1
                continue
            try:
                accept_sale_reversal(request.user, reversal.pk)
            except SaleError as error:
                self.message_user(
                    request,
                    f"Request #{reversal.pk}: {error}",
                    level=messages.ERROR,
                )
            else:
                accepted_count += 1

        if accepted_count:
            self.message_user(
                request,
                f"Accepted {accepted_count} reversal request(s).",
                level=messages.SUCCESS,
            )
        if skipped_count:
            self.message_user(
                request,
                f"Skipped {skipped_count} request(s) because they were no longer pending.",
                level=messages.WARNING,
            )

    @admin.action(description="Reject selected pending reversal requests")
    def reject_selected(self, request, queryset):
        rejected_count = 0
        skipped_count = 0

        for reversal in queryset:
            if reversal.status != SaleReversal.PENDING:
                skipped_count += 1
                continue
            try:
                reject_sale_reversal(request.user, reversal.pk)
            except SaleError as error:
                self.message_user(
                    request,
                    f"Request #{reversal.pk}: {error}",
                    level=messages.ERROR,
                )
            else:
                rejected_count += 1

        if rejected_count:
            self.message_user(
                request,
                f"Rejected {rejected_count} reversal request(s).",
                level=messages.SUCCESS,
            )
        if skipped_count:
            self.message_user(
                request,
                f"Skipped {skipped_count} request(s) because they were no longer pending.",
                level=messages.WARNING,
            )

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(Payment)
class PaymentAdmin(admin.ModelAdmin):
    list_display = ("id", "customer", "amount", "received_by", "timestamp", "voided")
    list_filter = ("received_by", "timestamp")
    search_fields = ("customer__name",)
    readonly_fields = ("customer", "amount", "received_by", "timestamp")

    @admin.display(boolean=True, description="Voided")
    def voided(self, obj):
        return obj.correction_requests.filter(status=PaymentCorrection.ACCEPTED).exists()

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(PaymentCorrection)
class PaymentCorrectionAdmin(admin.ModelAdmin):
    """The owner's Accept / Reject screen for payment voids."""

    list_display = (
        "id",
        "payment",
        "requested_by",
        "reason",
        "timestamp",
        "status",
        "decided_by",
        "decided_at",
        "amount_reversed",
    )
    list_filter = ("status", "requested_by", "timestamp")
    search_fields = ("reason", "payment__customer__name")
    readonly_fields = (
        "payment",
        "requested_by",
        "reason",
        "timestamp",
        "status",
        "decided_by",
        "decided_at",
        "amount_reversed",
    )
    actions = ("accept_selected", "reject_selected")

    def _decide(self, request, queryset, decide, done_word):
        count = 0
        for correction in queryset:
            try:
                decide(request.user, correction.pk)
            except SaleError as error:
                self.message_user(
                    request,
                    f"Request #{correction.pk}: {error}",
                    level=messages.ERROR,
                )
            else:
                count += 1
        if count:
            self.message_user(
                request,
                f"{done_word} {count} void request(s).",
                level=messages.SUCCESS,
            )

    @admin.action(description="Accept selected void requests")
    def accept_selected(self, request, queryset):
        self._decide(request, queryset, accept_payment_correction, "Accepted")

    @admin.action(description="Reject selected void requests")
    def reject_selected(self, request, queryset):
        self._decide(request, queryset, reject_payment_correction, "Rejected")

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(Expense)
class ExpenseAdmin(admin.ModelAdmin):
    list_display = ("id", "timestamp", "reason", "amount", "recorded_by", "voided")
    list_filter = ("recorded_by", "timestamp")
    search_fields = ("reason",)
    readonly_fields = ("amount", "reason", "recorded_by", "timestamp", "voided_by", "voided_at")
    actions = ("void_selected",)

    @admin.display(boolean=True, description="Voided")
    def voided(self, obj):
        return obj.voided_at is not None

    @admin.action(description="Void selected expenses (wrong entries)")
    def void_selected(self, request, queryset):
        for expense in queryset:
            try:
                void_expense(request.user, expense.pk)
            except SaleError as error:
                self.message_user(request, f"Expense #{expense.pk}: {error}", level=messages.ERROR)
            else:
                self.message_user(request, f"Expense #{expense.pk} voided.", level=messages.SUCCESS)

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


class StockCountLineInline(admin.TabularInline):
    model = StockCountLine
    extra = 0
    can_delete = False
    fields = ("item", "system_quantity", "counted", "result", "cost_of_difference")
    readonly_fields = fields

    @admin.display(description="Result")
    def result(self, obj):
        if obj.difference < 0:
            return f"{-obj.difference} MISSING"
        if obj.difference > 0:
            return f"{obj.difference} extra"
        return "Matches"

    @admin.display(description="Cost of difference")
    def cost_of_difference(self, obj):
        return abs(obj.difference) * obj.unit_cost_price

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(StockCount)
class StockCountAdmin(admin.ModelAdmin):
    list_display = ("id", "timestamp", "counted_by", "kind", "missing_units", "missing_cost", "extra_units", "note")
    list_filter = ("kind", "counted_by", "timestamp")
    readonly_fields = ("kind", "counted_by", "timestamp", "note")
    inlines = [StockCountLineInline]

    def get_queryset(self, request):
        return super().get_queryset(request).prefetch_related("lines")

    @admin.display(description="Missing units")
    def missing_units(self, obj):
        return sum(-line.difference for line in obj.lines.all() if line.difference < 0)

    @admin.display(description="Missing (cost)")
    def missing_cost(self, obj):
        return sum(
            -line.difference * line.unit_cost_price
            for line in obj.lines.all() if line.difference < 0
        )

    @admin.display(description="Extra units")
    def extra_units(self, obj):
        return sum(line.difference for line in obj.lines.all() if line.difference > 0)

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


class QuotationLineInline(admin.TabularInline):
    model = QuotationLine
    extra = 0
    can_delete = False
    fields = ("item", "quantity", "unit_price", "line_total")
    readonly_fields = fields

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(Quotation)
class QuotationAdmin(admin.ModelAdmin):
    """Pro forma invoices, so the owner can see which were written."""

    list_display = ("id", "timestamp", "created_by", "customer", "customer_name", "total_amount")
    list_filter = ("created_by", "timestamp")
    readonly_fields = ("created_by", "timestamp", "customer", "customer_name", "total_amount")
    inlines = [QuotationLineInline]

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(CreditApproval)
class CreditApprovalAdmin(admin.ModelAdmin):
    list_display = (
        "id",
        "customer",
        "extra_amount",
        "created_by",
        "created_at",
        "expires_at",
    )
    list_filter = ("created_by", "created_at")
    search_fields = ("customer__name",)
    readonly_fields = ("created_by", "created_at", "expires_at")

    def get_fields(self, request, obj=None):
        if obj is None:
            return ("customer", "extra_amount")
        return ("customer", "extra_amount", "created_by", "created_at", "expires_at")

    def save_model(self, request, obj, form, change):
        if not change:
            obj.created_by = request.user
        super().save_model(request, obj, form, change)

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
        if not self.errors:
            try:
                check_stock_movement(
                    cleaned.get("item"),
                    cleaned.get("kind"),
                    cleaned.get("quantity"),
                    cleaned.get("note"),
                    cleaned.get("new_cost_price"),
                )
            except SaleError as error:
                raise forms.ValidationError(str(error))
        return cleaned


@admin.register(StockMovement)
class StockMovementAdmin(admin.ModelAdmin):
    form = StockMovementForm
    list_display = (
        "id",
        "created_at",
        "item",
        "kind",
        "quantity",
        "stock_after",
        "new_cost_price",
        "created_by",
    )
    list_filter = ("kind", "created_by", "created_at")
    search_fields = ("item__name", "item__sku", "note")
    readonly_fields = ("stock_after", "created_by", "created_at")

    def get_fields(self, request, obj=None):
        if obj is None:
            return ("item", "kind", "quantity", "new_cost_price", "note")
        return (
            "item",
            "kind",
            "quantity",
            "new_cost_price",
            "note",
            "stock_after",
            "created_by",
            "created_at",
        )

    def save_model(self, request, obj, form, change):
        if not change:
            apply_stock_movement(request.user, obj)

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False