# Liber Holdings – Odoo 17 → 20 module port: status (12 Dec 2026)

Test bed: Odoo 20.0 community source (11 Dec 2026) + `liber20`, the upgraded Liber database from Odoo's test
upgrade (5000850-upgraded), kept untouched; every real-data test runs on a fresh copy of it. Enterprise apps are
not available locally (see "Not testable here").

**Result (final rehearsal, 12 Dec): all 23 modules of the 20.0 branch update/install on the real data in one run
(≈2 min), 5 retired modules uninstall cleanly, 9,454 view trees validate, 51 unit tests + 12 functional scripts pass,
all websites render (40 pages, product pages, 6 sitemaps), dashboards run on real figures, and a 17 → 20 feature
audit (actions, menus, reports, labels, crons, routes, release notes 18-20) found nothing lost.**

## Modules

| # | Module | Status | Tested with |
|---|---|---|---|
| 1 | asset_number_customization | Ported | functional script; real-data upgrade |
| 2 | bulk_sales_order_confirmation | **Retired** | replaced by multiple_order_confirm (same Actions entry) |
| 3 | multiple_order_confirm | Ported (20.0.1.1.0) | list buttons + Actions menu on sales and purchase; skips confirmed |
| 4 | cold_customer_tracker | Ported (20.0.1.1.0) | wizard on top of the auto tracker's flag |
| 5 | cold_customer_auto_tracker | Ported (20.0.1.1.0) | sole owner of the flag; rolling window; recompute on update |
| 6 | liber_variant_matching | Ported | 4 tests |
| 7 | product_variant_combination_fix | Ported | 4 tests |
| 8 | liber_customization | Ported | SO, delivery slip, invoice, labels (browser click path); discount + COGS invoices on real data |
| 9 | mail_multicompany | Ported | 2 tests, company-restricted mail servers |
| 10 | mail_mass_mailing_deliverability | Ported | settings, parameters, cron |
| 11 | liber_website_customizations | Ported | browser test, product SEO text |
| 12 | website_blog_auto_translate | Ported | 24 tests (incl. sitemap with themes installed); label step on real data |
| 13 | threshold_report | Ported | 16 tests, Excel |
| 14 | threshold_report_ap_import | Ported | rule → preview → report |
| 15 | threshold_report_dashboard | Ported | refresh, cron, Chrome on real data (RBC, 7 charts) |
| 16 | axiom_income_statement | Ported | functional script; real data: TC FY revenue = SQL invoice total to the cent; Chrome (4 charts) |
| 17 | axiom_invoice_comparison | Ported | functional script incl. Odoo 18+ budgets; real budgets = SQL ($3,567,457.11); Chrome (5 charts) |
| 18 | account_parent → **liber_account_hierarchy** | Replaced (20.0.1.1.0) | Odoo 20 native parent accounts; 1,170/1,211 linked (41 = top sections); no chatter noise |
| 19 | liber_holdings_theme | Ported | real-data upgrade with migrations; Liber sites; quote form → lead; RFQ-only cart/checkout/payment rules; per-website "Liber design" switch |
| 20 | rbc_industrial_theme | Ported | RBC site EN/es_MX, quick-add to cart, product page |
| 21 | tooling_components_theme | Ported | TC site EN/es_MX, header, product page |
| 22 | globe_electric_theme | Ported | Globe site, view-only product page |
| 23 | rbc_interchange_rfq | Ported | applies to the pilot page (view 7451) on real data |
| 24 | **liber_site_patches** | Rebuilt from DB | same 7 views adopted; TC About / Solutions content |
| – | tc_bordignon_images, liber_website_fix, liber_odoo20_action_fix, account_parent, bulk_sales_order_confirmation | Retired | uninstalled at go-live (photos stay on the 786 variants) |
| – | liber_login_aliases, google_contacts_sync | Not in 20.0 branch | not installed in production (login aliases live in liber_holdings_theme) |
| 25 | compliance_governance_dashboard | Ported (imported → repository) | real data: 150 actions, crons, lists, audit PDF; access rights + members restored. Static CSS/JS pending the original zip |

## For Dale / decisions

| Topic | What changes | Decision needed |
|---|---|---|
| Liber Holdings + Liber Industrial look | Liber's theme CSS/JS never loaded in production; on 20 the intended red design appears. | Done: per-website switch in Website > Settings ("Liber design"), on by default. Dale only chooses on/off. |
| Chart of accounts | All 1,211 accounts are now in the tree (the "01 .1 Asset" header was created for Liber Holdings). 23 accounts have a code range that doesn't match their type (cards/loans in 01.1.1xx, fees 01.1.206/207, Prepayments 02.1.204). | Optional: Dale re-codes them; nothing breaks if he doesn't. |
| Cold customer modules | Done: one stored flag, rolling 12-month window, recomputed at go-live. | Confirm the 12-month window. |
| Duplicate bulk-confirm modules | Done: bulk_sales_order_confirmation retired; multiple_order_confirm covers it. | None. |
| Invoice tax column | Follows Odoo 20's tax display setting (document_tax_mode). | Confirm on a printed invoice. |
| Studio field | `x_studio_include_in_restocking_fee_1` (invoice lines) is required but empty on old lines; Odoo logs it at each update (also on 17). | Optional: make it not required in Studio. |

## Not testable here (check on the Odoo.sh staging build)

Enterprise code: threshold_report Net Profit (uses enterprise P&L), 6 Studio/custom back-office views that reference
enterprise fields (account.move, account.move.line, journal, analytic account, partner, sale order), the
`documents.document` activities error, the Transfers map view (web_map), website_appointment / design themes
assets, product photos (the local filestore is partial: pages request the right image, the file itself is a
placeholder here).

Test note: run `tests/invoice_comparison.py` first on a fresh database; five scripts commit data (the dashboards
read in their own transaction) and their invoices would enter its totals.
