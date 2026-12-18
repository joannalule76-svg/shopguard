from django.contrib.auth import views as auth_views
from django.urls import path

from . import report_views, setup_views, shop_settings_views, views

urlpatterns = [
    path("", views.home, name="home"),
    path("shop-settings/", shop_settings_views.shop_settings, name="shop_settings"),
    path("setup/", setup_views.first_run_setup, name="first_run_setup"),
    path("login/", setup_views.LoginView.as_view(), name="login"),
    path("logout/", auth_views.LogoutView.as_view(), name="logout"),
    path("sales/", views.sales_entry, name="sales_entry"),
    path("payments/new/", views.receive_payment, name="receive_payment"),
    path("customers/", views.customer_balances, name="customer_balances"),
    path("reports/debts/", views.debt_report, name="debt_report"),
    path("reports/profit/", report_views.profit_report, name="profit_report"),
    path("reports/stock-check/", report_views.stock_check, name="stock_check"),
    path("expenses/", views.expenses, name="expenses"),
    path("shift/", views.shift_count, name="shift_count"),
    path("today/", views.todays_sales, name="todays_sales"),
    path("my-sales/", views.my_sales, name="my_sales"),
    path(
        "my-sales/reversal/<int:sale_line_id>/",
        views.request_reversal,
        name="request_reversal",
    ),
    path("my-payments/", views.my_payments, name="my_payments"),
    path("my-payments/void/<int:payment_id>/", views.request_void, name="request_void"),
    path("receipt/combined/", views.combined_receipt, name="combined_receipt"),
    path("quotation/<int:quotation_id>/", views.quotation, name="quotation"),
    path("invoice/<int:sale_id>/", views.invoice, name="invoice"),
    path("receipt/<int:sale_id>/", views.receipt, name="receipt"),
    path("payment-receipt/<int:payment_id>/", views.payment_receipt, name="payment_receipt"),
]
