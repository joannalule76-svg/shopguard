ShopGuard Admin Styling — Step 2

This patch styles Django's owner/admin pages to match the approved ShopGuard look: graphite header and navigation, warm light content, amber buttons, the LMBK logo, bordered tables, and visible row shading before hover. The sidebar, search area, and filters use light surfaces instead of dark panels. It also replaces Django's default admin headings and browser-tab title with ShopGuard wording.

Apply the ZIP into D:\shopguard, the folder containing manage.py. Allow the files to merge/replace.
Then run:
  Set-Location D:\shopguard
  .\venv\Scripts\Activate.ps1
  python manage.py check

Open the Admin panel in ShopGuard and refresh the page. This patch changes presentation and admin labels only; it does not change models, database contents, or sales records.
