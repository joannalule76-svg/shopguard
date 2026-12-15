from django.contrib.auth import views as auth_views
from django.urls import path

from . import views

urlpatterns = [
    path("", views.home, name="home"),
    path("login/", auth_views.LoginView.as_view(template_name="inventory/login.html"), name="login"),
    path("logout/", auth_views.LogoutView.as_view(), name="logout"),
    path("sales/", views.sales_entry, name="sales_entry"),
    path("payments/new/", views.receive_payment, name="receive_payment"),
    path("customers/", views.customer_balances, name="customer_balances"),
    path("today/", views.todays_sales, name="todays_sales"),
    path("my-sales/", views.my_sales, name="my_sales"),
    path(
    "my-sales/reversal/<int:sale_line_id>/",
    views.request_reversal,
    name="request_reversal",
                                                                                                                                                                                                                                                                                                                                        ),
    path("invoice/<int:sale_id>/", views.invoice, name="invoice"),
    path("receipt/<int:sale_id>/", views.receipt, name="receipt"),
    path("payment-receipt/<int:payment_id>/", views.payment_receipt, name="payment_receipt"),
]
