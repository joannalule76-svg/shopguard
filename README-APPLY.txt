ShopGuard Sales Desk styling — Step 4

Updates the on-screen Sales Desk to match the approved counter layout:
- Search available stock by item name or SKU.
- See stock quantity and listed price.
- Quick-add one item at listed price, or use manual entry to choose quantity and bargain price (subject to the existing price floor).
- View basket quantities, unit prices, line totals, and the sale total.
- Choose the customer/payment amount and confirm the sale.

This changes the on-screen workflow and adds stock search; it does not change sale transaction rules, migrations, or printed documents. Receipts and other printables remain black and white.

Apply this ZIP into D:\shopguard, replacing the included files. Then run:
  Set-Location D:\shopguard
  .\venv\Scripts\Activate.ps1
  python manage.py check

Refresh ShopGuard and test with an item already in stock. No migration is needed.
