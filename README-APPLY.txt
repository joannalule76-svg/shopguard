ShopGuard styling step 1
========================

This patch applies the approved warm ivory, graphite, and amber shared layout to the main app pages, adds the LMBK logo, and removes offline/local-mode wording.

It also reads the existing SHOP_NAME and SHOP_PHONE settings into the shared page templates. The database is not changed and no migrations are needed.

Apply on Windows:
1. Extract this ZIP into D:\shopguard (the folder containing manage.py), replacing files when asked.
2. In PowerShell run:
   Set-Location D:\shopguard
   .\venv\Scripts\Activate.ps1
   python manage.py check
3. Start ShopGuard and refresh the browser.

This is the first styling step. The editable Shop Settings screen for other shops is a later step; this patch uses the shop identity currently configured in config/settings.py.
