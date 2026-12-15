
## 17.0.10.6.0 - shop sidebar restructure (fixes the import errors)
The filter panel is a standalone template; liber_holdings_theme 17.0.1.62 is the single owner of the shop sidebar and shows the right panel per website. Themes no longer replace the sidebar themselves, so their imports cannot fail on it in any order. Upgrading an existing install: run prepare_theme_upgrade.py before and after importing.

## 17.0.10.6.1 - self-healing import
Imports from the frontend in any order and on any database state: a preflight switches off old Liber group shop views (site copies included) and restores edited Odoo shop views before the module's views load; a postflight switches the new shop view back on. Product pages no longer need Liber's Python code. Tested on a production-like database (old versions, edited Odoo view, 3 shop site copies, a leftover view) in both import orders: all four imported, every website's home, shop and product page 200, 0 errors.
