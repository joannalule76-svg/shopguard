ShopGuard table, signature and money display patch

Based on the public GitHub main branch as read on 16 December 2026.

WHAT THIS PATCH CHANGES
- Adds clear borders between columns and rows in the app tables and Django admin tables.
- Adds customer and owner/authorized representative signature lines to the pro forma, sale receipt, combined receipt and payment receipt. The invoice owner label is also clarified.
- Displays money amounts to zero decimal places, rounded to the nearest whole shilling and with thousands separators.
- Keeps database values, calculations, and form entry precision unchanged. Only displayed money is rounded.

HOW TO APPLY ON WINDOWS / POWERSHELL
1. Make a backup of your project folder and database first.
2. Extract this ZIP into the ShopGuard project folder (the folder containing manage.py). Allow the files to merge and replace existing files when prompted.
3. Activate the project virtual environment:
   .\\venv\\Scripts\\Activate.ps1
4. Run the final check:
   python manage.py check
5. If it reports no issues, start the app and inspect the sales page, reports, admin tables, pro forma, receipt, combined receipt, and payment receipt in the browser/print preview.

This patch contains only the listed replacements/additions. It does not include your database or overwrite settings.py.
