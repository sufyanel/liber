# Odoo 20 go-live runbook – Liber Holdings (custom modules)

Rehearsed end to end on a fresh copy of Odoo's upgraded database (request 5000850) with the 20.0 community code of
14 Dec 2026: one update run (about 3.5 min locally), no error from the custom modules, 1,653 back-office views and
12,836 website templates valid. **No `-u all` on production without 24 h notice and Dale's written approval.**

| # | Step | How | Check |
|---|---|---|---|
| 1 | Branch | Odoo.sh builds `main` of this repository (requirements.txt installs deep-translator). | Build green |
| 2 | Update | The Odoo.sh upgrade build updates every custom module (they are "to upgrade" after Odoo's upgrade). Locally: `odoo-bin -u <all modules of this repository> --stop-after-init`. Nothing else: the same run removes the 5 retired modules, installs liber_account_hierarchy and liber_studio_customizations, and converts the imported modules to repository modules. | Log lines "Liber 20.0 go-live: retired modules marked for removal", "Liber Studio customizations: 27 existing records adopted", "42 views re-activated"; Apps shows no module "to upgrade" |
| 3 | Back office | Open an invoice, a credit note (Restocking Fee button), Quotations list, a transfer (Customer of), a purchase order list, Settings > Users (Alternative Logins tab) | All open, columns as in 17 |
| 4 | Documents | With all companies selected, print a delivery slip, an invoice, a quotation for a product with a Brand attribute | Header shows the document's own company; brand line under the product |
| 5 | Websites | Each site as a visitor and signed in as an editor (also with Edit): home, /shop, a product, /quote, /contactus, /blog, /sitemap.xml, /es_MX (not Liber Holdings) | 200, no error banner, editor opens |
| 6 | Sign-in | Add an alternative login on a test user, sign in with it on a website | Signs in; Settings > Users > Alternative login attempts lists it |
| 7 | Dashboards | Income Statement, Invoice Comparison, Threshold, Compliance: Refresh | Figures and charts, icons visible |
| 8 | Scheduled actions | Production keeps its 17 schedule. A test database comes neutralized: switch on only what you test | Settings > Technical > Scheduled Actions |

Odoo.sh build status: a new commit must show **Test: Success**. Locally reproduced before each push: fresh database with demo data installing every module with its tests, and update with tests of a copy of the go-live database (0 errors, 0 failed tests).

Rollback: restore the pre-upgrade backup (Odoo.sh). The update itself is one transaction per module run: if it fails,
nothing is half-applied and Odoo resets the module states.

Fallback only (if a module ever stays "to upgrade" because its code is missing): `odoo-bin shell -d <db> < porting/tools/retire.py`.
