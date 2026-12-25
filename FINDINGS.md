# Odoo 20 port – findings log

| Module | Finding | Action taken |
|---|---|---|
| (all) | Odoo 20 removed `ir.model.access` (CSV) and `ir.rule`; both are now `ir.access` (`security/ir.access.csv`, columns id,name,model_id,group_id/id,operation,domain). A row without a group is a *restriction*, not a grant. | Converted every CSV with tools/acl17to20.py. 17.0 group-less grants on back-office models become grants to `base.group_user`. |
| (all) | `ir.config_parameter.get_param/set_param` removed in Odoo 20 (`get_str/get_int/get_bool/set_str`). | Replaced. |
| (all) | `numbercall` removed from `ir.cron` (Odoo 18). | Removed from cron XML. |
| (all) | Boolean search methods receive `in`/`not in` with a list in Odoo 18+. | Search methods accept both forms. |
| asset_number_customization | `create()` was declared `model_create_multi` but read `vals` as a dict (crashes on multi-line create); `default=datetime.today()` froze the date at server start. | Rewritten as proper multi-create; `fields.Date.context_today`. |
| asset_number_customization | Sales tab and order-line list changed in Odoo 20 (lines grouped in `column product_and_description`). These are the two disabled views in Odoo's upgrade report. | New xpaths. |
| cold_customer_tracker / cold_customer_auto_tracker | Both modules defined `res.partner.is_cold_customer`; in production the non-stored version won, so the daily scheduled action wrote nothing and 1,891 stored flags were stale. | **Fixed (20.0.1.1.0).** The auto tracker alone owns the stored flag, worked out per company on a rolling window (`cold_customer_window_months`, default 12; 0 = the old fixed dates). The tracker keeps its wizard and menu on top of it. Migration recomputes every flag. Tested: company level, window, fallback, wizard. |
| bulk_sales_order_confirmation / multiple_order_confirm | Two modules gave the same "confirm selected quotations" feature. | **bulk_sales_order_confirmation retired** (uninstalled at go-live). multiple_order_confirm adds the same Actions-menu entry on sales and purchase lists; already-confirmed orders are skipped (tested). |
| multiple_order_confirm | Buttons relied on `active_ids`; Odoo 20 list header buttons pass the selection as records. | Uses the selection, `active_ids` as fallback. |
| (all) | **Odoo 20 server-side QWeb dropped `t-esc`**: it is ignored with only a log warning, so the value silently disappears from PDFs and web pages. | All `t-esc` converted to `t-out` (same escaping) in every module, including OWL templates. |
| (all) | `ir.actions.report.report_file` removed. | Field removed from report records. |
| (all) | `res.groups.category_id` removed (Odoo 19 privileges). | Field removed; groups stay technical. |
| liber_customization | Discount-allocation recursion fix (account.move.line) is fixed in Odoo 20 core (the compute only assigns its own lines). | Override removed. **Verified on real data**: invoice with a 10% discount and a discount allocation account posts with its 2 discount lines, no recursion. The removed anglo-saxon COGS override was a copy of core 17; Odoo 20 posts the 2 COGS lines itself (tested on RBC). |
| liber_customization | Invoice "Amount" column used Liber groups Tax display B2B (7 users) / B2C (0 users); Odoo 20 has a per-invoice tax-excluded / tax-included mode. | Report follows Odoo 20's mode (B2B = tax excluded, the default). Groups kept for data compatibility. |
| liber_customization | Reports replaced whole Odoo 17 tables; Odoo 20 tables have sections, sub-sections and collapsed groups. | Rewritten as targeted changes on the Odoo 20 layout (Product + Description columns, 2-decimal unit price, no Taxes column). Description logic moved to a Python helper. |
| liber_customization | Label print format '2x7xprice' no longer exists; `move_ids_without_package` removed. | Adapted. |
| mail_multicompany | The custom free-text `alias_domain` on mail aliases (and the CRM team form change, a disabled view in the upgrade report) duplicates Odoo's own alias domains (`alias_domain_id`). In the database every alias already points to the right alias domain. | Override and view removed; Odoo 20 standard alias domains used. |
| mail_multicompany | Two global record rules (mail servers, outgoing mails) per company. | Re-created as `ir.access` restrictions with the same xml ids. Company-restricted server visibility tested. |
| mail_mass_mailing_deliverability | `set_param` in the install hook. | `set_str`. |
| (all) | A module description `index.html` starting with an `<?xml ?>` declaration breaks module install on Odoo 20. | Declaration removed. |
| liber_website_customizations | `website_sale_wishlist` merged into `website_sale`; snippets panel now grouped; public widgets replaced by Interactions; product page options moved to the CTA wrapper template; eCommerce fields moved to the 'eCommerce' tab (disabled view in the upgrade report). | Dependency dropped; snippet registered in the Content group; embed-code repair rewritten as an Interaction patch (browser test passes); SEO description placed below the options. |
| website_blog_auto_translate | Odoo 20: blog listing no longer returns `first_post` (the 17.0 override would give **HTTP 500 on every /blog page**); `Field.get_trans_terms` removed; `url_for` / `slug` became `ir.http._url_for/_slug`; blog `post_date` renamed `published_date`; list view has no `is_published` (disabled view in the report). | All adapted; 24/24 unit and rendering tests pass, including sitemap and old-URL redirects. |
| (all) | **Views that Odoo's upgrade disabled stay disabled when the module is updated**, so the feature silently stays off in production. | Every disabled view of a ported module is re-enabled explicitly in its 20.0 version (verified on the upgraded Liber database). |
| (all) | **`_sql_constraints` is ignored by Odoo 20** (unique rules silently disappear). | Converted to `models.Constraint` attributes with the same names (tools/sqlcons.py). |
| (all) | **`ir.attachment.datas` no longer exists in Odoo 20**; files are written/read through `raw` (bytes). Any create with `datas` fails. | Excel/CSV downloads now create attachments with `raw`. |
| (all) | `account.account.company_id` became `company_ids` (Odoo 18). | Adapted in code and tests. |
| (all) | `read_group` replaced by `_read_group` (tuples) for internal queries. | Converted. |
| threshold_report | Net profit comes from the enterprise P&L report (`account_reports`), which is not a declared dependency. | Guarded so the report still runs if that report is missing; must be checked on staging with Enterprise. |
| (all JS) | **Odoo 20 runs Owl 3**: `useState`, `useRef`, `reactive` are gone, `static props` is ignored (components crash), templates read the component through `this.`, `t-model` and `t-ref` take signals. | Odoo's `upgrade_code --script owl3-migration` applied, then fixed by hand: `useProps(standardActionServiceProps)`, `signal.ref()` refs, `t-model.proxy`, `useService("action"/"notification")` (the script's plugin calls crash in client actions). Each dashboard opened in Chrome and checked. |
| (all) | `read_group` in Odoo 20 has a new signature `(domain, groupby, aggregates)` and returns tuples; 17.0 calls silently return wrong data or crash. | Rewritten in Python and in server actions. |
| (all) | Search views: `<group expand="0" string=...>` is rejected by the Odoo 20 view validator. | Attributes removed. |
| threshold_report_dashboard | New account type `expense_other` in Odoo 20 would be left out of Net Profit. | Added to the P&L account types (Python and JS). |
| (all) | Odoo 20 `read_group` returns **plain ids** (not records) for many2one groups. | Server actions use the ids directly (fixed in income statement and threshold dashboard). |
| axiom_income_statement / threshold modules | **Account codes are per company since Odoo 18** (`code` is computed from `code_store` for the active company). A search by code across several companies silently misses the other companies' accounts. `account.account.company_id` no longer exists. | Code lookups run company by company with `with_company`; company filters use `company_ids`; account lists show `company_ids`. |
| axiom_income_statement | Spreadsheet export created its file with `datas`. | `raw`. |
| axiom_invoice_comparison | **Budgets were rebuilt by Odoo 18+**: `crossovered.budget(.lines)` → `budget.analytic` / `budget.line`; `planned_amount` → `budget_amount`; budgetary positions (`account.budget.post`) no longer exist. The upgrade put each customer's analytic account in a plan column `x_plan2_id` (plan "Budget Accounts") and the old positions became analytic accounts in `x_plan3_id` ("Sales-RBC Industrial LLC" / "Sales-Tooling Components"). | Budget lookup reads every stored analytic column of `budget.line` and takes the one with a customer. "Income positions" filter replaced by budget type Revenue/Both; states confirm/validate/done → confirmed/done. The *Budgetary Positions* field on the dashboard is removed (nothing left to select). Verified on the real data: 140 lines, **$3,567,457.11** for 2026 = independent SQL total. 47 negative Tooling lines (−$13,999.09) stay excluded, as in 17.0. |
| axiom_invoice_comparison, axiom_income_statement | `check_access_rule()` removed in Odoo 20 (crash on every chart drill-down). | `check_access('read')`. |
| (all) | `ir.attachment.raw` now returns a `BinaryValue` object, not bytes: `.raw.decode()` raises. | `bytes(att.raw)`. **Affects rbc_interchange_rfq (view restore) and product_translate_es (CSV import)** - fixed in their ports. |
| (real DB) | 6 Studio/custom views on res.partner, account.move(.line), account.journal, account.analytic.account and sale.order reference fields of enterprise apps; they could not be validated locally (no enterprise code here). | Recheck on the Odoo.sh staging build. |
| account_parent | **Retired.** Odoo 18+ ships the same feature natively (`account.account.parent_id`, hierarchy-indented chart, enterprise reports with hierarchy subtotals). The upgrade kept the column but **left every account unlinked** and turned the 238 `view` headers into Off-Balance accounts. | Removed from the 20.0 branch; uninstall step tested on a copy of the real DB (clean, core columns kept). New `liber_account_hierarchy` (20.0.1.1.0) relinks from the dotted codes, places numeric-code accounts by account type under their section, creates the missing "01 .1 Asset" at Liber Holdings and treats Tooling's "06" as its section head: **1,170 / 1,211 accounts linked, the other 41 are the top sections.** 23 accounts sit in a code range that does not match their type (cards/loans in 01.1.1xx, fees 01.1.206/207, Prepayments 02.1.204): listed for Dale, not changed. |
| 4 themes + RFQ | **Upgrading on real data needs a migration path.** On update Odoo validates the whole inheritance tree of a template each time one view is written; the four themes inherit the same website_sale templates, so a sibling view not yet reloaded (17.0 xpath) breaks the load. | `migrations/20.0.1.0.0`: pre-migrate parks (deactivates) the theme views, post-migrate re-activates the ones still shipped. Translations untouched. Tested from the pristine upgraded DB: 42 views re-activated, 0 errors. |
| themes / database | **Problems already present in the upgraded database** (not caused by the port): (1) 6 hand-made views (Die Sets "contact for pricing" CTA/price, Liber "no prices", RBC brand order, TC/RBC "no add-to-cart on quote rows") point at Odoo 17 anchors -> **product pages error on all 6 websites**; (2) switched-off 17.0 copies of the shop/product page (Tooling Components, Roger Brown) block Odoo's copy step; (3) the upgrade added a **"Blog" item to all 6 menu bars** (duplicates Knowledge / Technical Resources / Blogs). | Repaired in liber_holdings_theme post-migrate: anchors re-pointed (content, conditions, translations kept); dead copies removed (editor zones were empty); upgrade Blog menu copies removed -> menus as on 17.0. Full validation after: 9,483 view trees, 0 errors (1 enterprise AI view not checkable locally). |
| themes | **Imported modules never update.** rbc/tc/globe themes, rbc_interchange_rfq and the axiom dashboards were installed with Apps > Import Module: Odoo skips them on -u and never loads their Python. | Each module's pre-migrate sets `imported = false`: from Odoo 20 they are regular modules from the repository. |
| liber_holdings_theme / globe | **Liber's theme.css, catalog.css and theme.js never loaded in production (17.0 either).** Odoo only loads a "Theme/..." category module's assets on the website whose theme_id is that module; none is. Globe's CSS loaded on 17.0 only because it was imported. | Category set to Website/Website (like RBC/TC) -> assets load (all rules scoped to `html[data-liber-theme]` / `-globe-`). **Visible change for Liber Holdings + Liber Industrial at go-live (intended design, never seen live) - review with Dale.** |
| website_sale 20 | Product page split into sub-templates (product_title, cta_wrapper), cart form removed, tile is an `<article>`, shop titles are t-call params, `products_prices` -> `get_product_prices()`, `request.website` -> `request.env.website`, `_get_canonical_url_localized` removed, `/shop/cart/update(_json)` -> `/shop/cart/add`, product type 'product' -> `is_storable`, shop grid options are website classes. | All re-anchored; quick-add uses /shop/cart/add (tested: item lands in cart); Liber RFQ-only cart rules re-mapped (tested: redirect + refusal); stock badges fixed. |
| themes | Odoo 20 adds an "All products" H1 above the shop -> two H1 per catalog. TC header: since Dale's "Die Spring Cross-Reference" item (8 Dec) the badges overlap the menu at 1400-1599px. | Default shop title hidden; TC badges from 1600px. |
| liber_site_patches | Installed in 17.0 by Import Module; no source in the repository. | **Rebuilt from the database** (7 views: TC About credentials + industries, TC Solutions lead + product-line + industry cards, 2 card templates; EN/es_MX inline). Same xml ids: the update adopts views 7444-7450. |
| tc_bordignon_images, liber_website_fix, liber_odoo20_action_fix | One-time data module (Bordignon photos, 322 KB action), an empty module and the Dec 2026 action-code patch (now inside the theme sources). | **Retired**: uninstalled at go-live (tested: modules removed, 786 variant images kept, all pages fine). |
| compliance_governance_dashboard | Imported module (no source here): 10 models, 158 fields, 41 views, 163 actions, 91 menus, 54 controls. Odoo's upgrade left it "to upgrade" and **dropped its 17 access rights and group members**: even the admin got "not allowed". Its 17 code also used removed Odoo 20 APIs (`check_access_rights`, `stock.scrap`, bank `acc_number`, `<tree>`, `datas`, `groups.users`, `get_param`). | **Now a repository module (20.0.1.0.0)**, rebuilt from its installed records with the same xml ids (`tools/export_imported.py`), ported, access rights restored from the 17 dump, members restored by login. Generated records (`cg_auto_*`, drill-down lists) stay owned by the module's sync job. Real data: 150 actions, 2 crons, 15 lists, audit PDF OK. Static CSS/JS/icons: the originals were only in production's filestore; placeholders until the 5.6.2 zip is added. |
| liber_holdings_theme | Backend JS patched `WebsitePreview._onPageUnload`, which Odoo 20 renamed (`WebsiteBuilderClientAction.onPageUnload`): an unresolved module on every backend page. | Patch moved to the new class (Odoo now guards the two documents; the patch adds the root-element check). |
| liber_holdings_theme | `Website._enumerate_pages` override lacked Odoo 20's `ignore_custom_homepage` argument: **/sitemap.xml 500 on every website**. Found by the blog module's test with the themes installed. | Signature takes `**kwargs`. All 5 sitemaps 200 (Liber 20 URLs, Globe 51: catalogs still excluded as Dale asked). |
| website_blog_auto_translate | Page labels were written as one translated arch string; Odoo 20 translates views term by term (`'str' object is not a mapping`), and the old way also overwrote a theme's own Spanish. | Term-by-term update via get_field_translations; only untranslated terms are filled. |
| (all) | Signature check of every Python override against its Odoo 20 parent; 51 module tests run together with the 4 themes installed. | 0 signature problems left; 51/51 tests pass. |
| liber_account_hierarchy | **Found in the go-live rehearsal:** relinking wrote a false "Code: 01.1 -> None" line into the chatter of 954 accounts. Codes are per company, and Odoo batches tracking for all companies in one company context, which reads the code as empty. The codes themselves were never changed. | Relinking runs with `mail_notrack` (`parent_id` is not a tracked field). Rehearsal after the fix: 0 chatter lines. |
| liber_holdings_theme | Decision for Dale: Liber's red design becomes visible at go-live. | Per-website switch: Website > Settings > "Liber design" (on by default). Off removes the Liber CSS/JS from that website only (website-scoped asset rules); tested on Liber Industrial. |
| liber_holdings_theme | Odoo 18.2 added a native "My addresses" portal page at `/my/addresses`, the same URL as Liber's 17 page; Odoo's route now serves it. | Equivalent feature, kept native. Tested as a portal user: delivery address added on the partner. |
| liber_customization | Odoo 20 moved delivery "Print Labels" to Print > **Labels** (gear menu). The 'Demo V.8 2010' label (stock.picking report) still gets its delivery from the browser context. | Clicked through in a browser on delivery 40640: Print > Labels > Demo V.8 2010 > Print downloads "Print Label.pdf" for that delivery. Still the wizard's default format, as in 17. |
| (17 -> 20 parity) | Release notes 18-20 checked against Liber's data and code. Payment states, blocking warnings (Liber has 0 warning messages), pricelist selector (no selectable pricelists, so none shown), zero-price "Hide Add To Cart" (mapped from 17), variant images (786 kept; pages use them), chatter history (605,548 change lines kept: the upgrade installed `mail_tracking`), manual bank entries (still allowed in this build; Liber posted 0 in 12 months). | Nothing lost. No change needed. |
| (17 -> 20 parity) | Every window action (20), menu (46), report (5 core PDFs with Liber columns + 2 labels), scheduled action (7) and HTTP route of the custom modules opened or run on the real data. | All work. Local-only noise: enterprise `documents`, `web_map` (Transfers map view), `account_accountant` invoice signature field. |
| (all, Dec 15 pass) | **45 server actions ran from data files on every module update** (17.0 import-era design): content corrections, menu order, Texas HUB clean-up, Spanish translation scripts, palette re-save, dashboard "refresh all", site-copy scripts. Upgrading any app the themes depend on (Website, Sales, Accounting) cascaded into all of them: one failing script failed the whole upgrade, every upgrade was slow, and live pages were re-edited each time. | All `<function ... run>` calls removed. One-time steps dropped (their effects are in the database); admin tools kept as on-demand actions; translations exported to `i18n/es_MX.po`; the 4 "Translate to Spanish" entries became module records (adopted). |
| liber_holdings_theme | **A scheduled job rewrote the login-page views every 5 minutes.** Each view write clears Odoo's template cache, so every website recompiled its pages every 5 minutes (also on 17). The alias sign-in itself re-posted the user's password from a hidden form rendered in the page. | Alternative logins now go through `res.users._get_login_domain` / `_login` (Python): no template, no copies, no password in the page; attempts still logged. Daily job only syncs names and purges the log. Tested over HTTP. |
| Studio (database) | **Invoice form and Quotations list could not open on Odoo 20**: two Studio views targeted elements Odoo 20 removed (`action_reload_ai_data`, quotation `create_date`). The Studio invoice list was switched off by the upgrade (`state` column renamed `status_in_payment`). | Packed into `liber_studio_customizations` with Odoo 20 anchors (records adopted, same ids). All 1,653 primary back-office views validate. |
| Studio (database) | Restocking Fee (Studio server action) searched accounts by `company_id` (gone since Odoo 18) and summed a hidden check box instead of the visible one. | Python button `action_liber_restocking_fee`: uses the visible "Include in Restocking Fee?", replaces a previous fee line, tested on a credit note. |
| theme scripts | **Variant brand lines had disappeared from delivery slips and invoices**: the 17.0 views called the shared template with `t-set` inside `t-call`, which Odoo 20 no longer passes to the called template. The quotation one was switched off by the upgrade. | Re-written with t-call parameters (Odoo 20 style) in `liber_studio_customizations`; tested on real deliveries, invoices and quotations. |
| (database) | 5 retired modules stayed "to upgrade" for ever on the Odoo.sh path (no code): "inconsistent states" at every start and scheduled actions held back. | liber_customization 20.0.1.1.0 pre-migrate marks them "to remove": the same update uninstalls them. |
| (database) | Odoo's upgrade left its tool marker `__need_dedent__` in 49 stored views: logged on every page compile. | Removed by liber_customization post-migrate (all languages). |
| (database) | Studio check box `x_studio_include_in_restocking_fee_1` required but empty on old lines: error at every update. | Empty = not ticked; no longer required. |
| (database) | "PO Chatter - Company Sender": automation without any action, run on every chatter message. | Archived. |
| (database) | Website order e-mail template used `{{ }}` in the body (printed literally); two quotation templates had a broken `mailto:` link. | Body in QWeb; links fixed. |
| (Odoo 20) | FontAwesome is gone in Odoo 20 (Material Symbols). Dashboard and compliance icons were blank. | Odoo's `upgrade_code` 19.5 icon script applied; compliance area icons mapped at render time. |
| compliance_governance_dashboard | Replaced by Axiom's 20.0.5.8.0 build. | Migration flips `imported`, restores the 17 group members (Dale, Aleem, Sarah managers; Carlos, Nicole viewers). |
| database (Dec 12 zip) | The earlier go-live database had no `ai_embedding` table (no pgvector in the old sandbox). | Rebuilt with pgvector; table present. |

## 15 Dec 2026, second pass: website broken for logged-in editors

- Every website page returned **500 for logged-in website editors** (Dale, admins), including the home page, the shop and the 404 page.
  Anonymous visitors were fine, which is why the first crawl did not see it.
- Cause: the theme views replaced the header, footer, blog and shop blocks with
  `<t t-if="theme">...</t><t t-else="">$0</t>`. The `$0` jump point drops editor branding on the original node, and in
  Odoo 20 a `t-call` that keeps its branding under an unbranded parent has its `data-oe-xpath` compiled as a
  t-call parameter, so the layout fails with `SyntaxError: (/values.get('data')/values['xpath'][8]/...)`.
- Fix (themes 20.0.1.2.0, liber_holdings_theme 20.0.2.1.0): each block is now two specs — `attributes` adds
  `and not (theme)` to the original node's `t-if`, `before` inserts the theme block. Same pages (rendered HTML
  compared before and after: identical apart from whitespace), and the original node keeps its branding.
- Check: every primary QWeb view compiled for all six websites with and without editor branding — 0 failures
  (before the fix: 2 failures per website); crawl of 5 sites as visitor and as admin, with and without the editor — all 200/302/404,
  one header and one footer per page, each theme's own header shown.

## 15 Dec 2026: wrong company on delivery slips

- With several companies selected, a Tooling Components delivery slip printed **Liber Holdings'** name, address and EIN
  in the header. The expense report did the same. Invoices, quotations, purchase orders and payment receipts were right.
- Cause: in Odoo 20 these two core reports call `web.external_layout` without passing the company, and a `t-call`
  no longer sees the caller's `o`, so the layout falls back to the current company.
- Fix: new module `liber_report_company` (installed by the update of `liber_customization` 20.0.1.2.0) passes
  `company="o.company_id.sudo()"` on the delivery slip and the first document's company on the expense report.
  Checked: delivery slip, expense report, quotation, purchase order and payment receipt of a Tooling Components
  record, printed with all six companies selected, all show Tooling Components.
- Not changed: the inventory count sheet (one sheet can list quants of several companies) shows the current company.

## 15 Dec 2026: Odoo.sh builds "Test: Failed" (5aea3dc, 0c8a50a)

Reproduced locally the two kinds of Odoo.sh build: a fresh database with demo data installing every module of the
repository with their tests, and an update with tests of a copy of the restored go-live backup (real data).

- **threshold_report** test errored on real data: `account.report` had no `get_options` (Enterprise report API).
  The net profit now uses the P&L report only when its API is there and works, otherwise it is computed from the
  income and expense accounts of the period (posted entries). 20.0.1.0.1.
- **product_variant_combination_fix** logged ERROR on real data: its test ran the one-time fix over every product of
  the database, and on template MH05-010 stripping the old variant collided with a clean duplicate that could not be
  merged (locked orders), so PostgreSQL refused the write. The fix now skips that case with a warning for manual
  review, a failure is logged as a warning, and the test runs on its own product only. 20.0.1.0.1.
- Build warnings removed: `@class` in xpaths (globe_electric_theme, liber_site_patches) replaced by `hasclass()`;
  `mail_multicompany` message company relabelled "Message Company" (same label as Odoo's field); README.md of
  liber_website_customizations and website_blog_auto_translate were rendered as RST with errors, a manifest
  description is now used; the RBC default-tax correction is logged as info.
- Result: fresh build with demo data 0 errors, 0 warnings, 53 tests passed (including the browser test of the
  embed snippet); update of the restored backup 0 errors, 51 tests passed. The only warnings left there are one-time
  ones of that older backup (Studio field labels fixed by the update itself, and the Studio journal view on an
  Enterprise field when Enterprise is absent locally); the new go-live database does not produce them.

## 15 Dec 2026: mobile header and packaging audit

- Mobile (390 px): a "Sign in" button pinned at the top right covered the announcement bar on RBC and Tooling
  Components and sat over the header on the other sites, and the RBC/TC mobile menu listed "Sign in" twice. The
  account script treated links hidden in the collapsed menu as missing. It now counts them and pins nothing when the
  menu is collapsed. The Liber Industrial hero badge wraps instead of being cut off. liber_holdings_theme 20.0.2.1.2.
- Checked on 5 sites x home/shop/contact at 390 px and 1440 px: no horizontal overflow; one Sign in for visitors,
  account menu and no Sign in for signed-in users, both mobile and desktop.
- Packaging audit of the go-live database: every manual model and field is owned by a repository module (x_plan
  fields are Odoo's own analytic-plan columns). Left in the database on purpose: Documents folder actions (36 server
  actions maintained in the Documents app), one Studio view on an Enterprise field, three Studio defaults, and an
  inactive hand-written scheduled action "Fix Missing Product Variant Combinations" (cron 58) that creates variants
  for every combination and commits mid-run: do not run it; delete it after Dale agrees.

## 15 Dec 2026: why every Odoo.sh build said "Test: Failed" (read from the Odoo.sh build logs)

- The production database on Odoo.sh is the go-live database imported on 12 Dec. It was prepared without the
  pgvector extension, so the AI app is installed but its `ai_embedding` table is missing. Odoo never recreates such
  a table by itself (the registry only calls `init()`), so every update logs "Model ai.embedding has no table" dozens of
  times and Odoo.sh marks the build failed; the build is then not promoted, so production stays on the old code.
- Fix: every Liber module carries `migrations/<version>/pre-ai-embedding.py`. Whichever module is updated first
  creates the table (same columns, keys and indexes as Odoo's own upgrade, created empty) before Odoo checks the
  tables. It does nothing when the table exists, when the AI app is not installed, or without the vector extension.
- The import of 5020032-upgraded.zip on 14 Dec failed at the unzip step: the production container disk is 98 % full
  (300 MB, trial project). That needs space freed or a paid/partner subscription, not code.
- Result of d457e2c on Odoo.sh: update without any ERROR (build "warning", production updated). Remaining
  warnings: one-time Studio label notices (gone after this update) and "Missing not-null constraint" on five
  required fields left by Odoo's upgrade. liber_customization 20.0.1.2.1 adds those constraints at the end of the
  update (empty values filled with the field's default first), as Odoo itself does when a field's module updates.

## 15 Dec 2026, third pass: alignment sweep on all five websites

Method: real data from the 5020032 upload, every page of every site (243 URLs
plus Spanish), at 390, 768, 1024 and 1440 px, scrolled through `#wrapwrap`
with animations frozen. Each flagged spot was screenshotted and checked by eye.
Tools: `tools/layout_audit.py`, `tools/snap.py`.

Root causes found and fixed (all CSS/templates, no data changes):

| Where | Symptom | Cause | Fix |
|---|---|---|---|
| All pages (new 17 view `liber_seo.shared_product_cross_domain_canonical`, made 11 Dec on 17) | every page 500 on 20 | calls `_get_canonical_url(canonical_params=...)`, removed in 20 | owned template in liber_holdings_theme, pre-migration drops the stray view and rewrites any arch using the old call |
| Liber home "Our companies" cards | dark band not full width, body text flush to the edge | old flex/centre rule plus `p-0 !important` on card body | theme.css block "family-of-companies cards" |
| Shop cards, all sites | SKU badge cut to "S…", Request Quote label clipped, footer drawn above the product name | Odoo 20 orders the card info as a flex column (title order 4); our footer had no order and double padding | footer `order: 10`, edge-to-edge padding, badge no longer shrinks, button label wraps |
| Shop page header, Liber/Industrial/Globe | white box with title flush to its edge; header also became sticky | `html[data-liber-theme] header` matched Odoo 20's new `<header id="o_wsale_products_header">` | rule scoped to `header#top`; header JS now reads `#wrapwrap` scroll (Odoo 20 scrolls there, not the window) |
| Product page "Multi-State Hub Fulfillment" and other icon circles | solid red disc, icon invisible | Odoo 20 ignores `.bg-opacity-*` on `.bg-<color>` | tint restored from `--<color>-rgb` |
| Liber home, About Us on phones | 9 to 15 px sideways scroll | `.g-5` rows pull out 24 px but Odoo 20 containers pad 15 px; a builder block saved without `.container` | gutter limited to 30 px below 992 px; bare `.s_allow_columns > .row` margins cleared |
| About Us at 1024 | grid text ran into "Our history" | builder grid rows fixed at 50 px | rows grow with content on the live site (editor unchanged) |
| RBC and TC contact / RFQ on phones | form squeezed into a 131 px column, page scrolls sideways | desktop two-column rule declared after the mobile rule with no media query | rule moved inside `min-width: 992px` |
| TC header 992 to 1439 px (Spanish to 1799 px), RBC 992 to 1279 px (Spanish to 1439 px) | menu ran under the quote button, badges and EN/ES switch | seven menu items plus tools no longer fit | menu takes its own row in that range |
| Globe header 901 to 1199 px | Sign in pushed 66 px (EN) / 108 px (ES) off screen | account item added after the one-line layout was tuned | menu on its own centred row in that range |
| TC Spanish hero on phones | "CONFIABILIDAD" ran 55 px off screen | later unscoped 3.2rem rule overrode the mobile size | fluid `clamp()` size |
| TC pin pages, Globe government page | spec tables ran off screen on phones | plain tables in page content | tables scroll sideways inside the page below 768 px |
| RBC/TC `<html>` attributes | still said 17.0 versions | stale strings | now the module version |

Back office: every one of the 473 menu actions was opened server side (views
built, fields checked against the model, first records read). No error came
from a Liber module. All remaining local errors belong to Enterprise modules
that are not in the local test source (ai_*, marketing_automation,
account_accountant, account_budget, etc.) and do not apply to Odoo.sh.

Verified on liberholdings.odoo.com after build ea1d00a (Test: Success): new
CSS served, companies cards fixed, shop cards fixed, shop header no longer sticky.

Not code, still open on production (data):
- Logos, product photos, documents and invoice PDFs show Odoo's grey camera
  placeholder. The database was imported without its filestore: the
  5020032 upload holds 317 files, the database references about 140,700.
  Re-import the Odoo 17 backup *with* filestore (Odoo.sh: Backups, download
  with filestore; or database manager zip), which needs storage above the
  1 GB trial limit.
- Canonical links point at alishamail335-cloud-liber-main-...dev.odoo.com
  because each website's Domain field still holds the dev URL. Set the real
  domain per website (Website, Settings, Domain) at go-live.

## 15 Dec 2026: custom code and process flow test (real data copy of 5020032)

- 51/51 custom module tests pass on real data; 9/9 custom crons, 14/14 custom
  mail templates, 221/239 custom server actions (rest need a selected record,
  a web request or a switched-off option) ran clean. Harness: `tools/flows.py`.
- Sale to cash, procure to pay, multi confirm, CRM, stock, credit note,
  restocking fee, MRP, expense and project flows pass in every company that
  has the setup. Income Statement, Invoice Comparison and budget lifecycle
  pass. Website quote/contact forms create their leads; portal address works
  through Odoo 20's native /my/addresses (the custom 17 page is now shadowed).
- Production (read only): every printout type renders for all six
  companies; no back office menu error comes from a custom module.
- Fixed: Liber footer links to /about-us and /news on sites without those
  pages (dd20ad5).
- Data, open: filestore missing; employee Roger Brown's contact belongs to
  Roger Brown Co (RBC expenses refused); Roger Brown Co payable account
  archived; RBC "Fluid Power" / "Rod End Bearings" and TC "Punches and Dies"
  categories empty, so their links 404 in Odoo 20; website domains.

## 15 Dec 2026, fourth pass: comparison with the original Odoo 17 themes

The four 17 modules sent by Ali (liber 17.0.2.0.2, rbc 17.0.10.7.2, tc
17.0.8.7.2, globe 17.0.2.4.3) were diffed against the repo. Their views, CSS
and JS are identical to the 17 baseline this port started from (that baseline
is one patch newer); only data/translation files differ. Nothing was missing
from the port. The misalignments come from Odoo 20 markup that the unchanged
17 CSS/JS no longer matches. Found by testing every theme selector against
rendered Odoo 20 pages, then fixed:

- Shop/category pages showed two product lists on Liber, Liber Industrial, TC
  and Globe: Odoo's grid (with the clipped spec badges in Ali's screenshot)
  and the theme catalog. 17 hid Odoo's grid via its `<table>`, which 20
  replaced with `section#o_wsale_products_grid`. The grid is now not rendered
  where a theme catalog replaces it (as RBC already did).
- Variant spec table and variant description never followed the chosen
  variant: 17 read `input.product_id`, 20 keeps `data-product-id`.
- Variant spec tables listed attributes twice (variant value + no-variant
  line for the same attribute).
- Odoo 20's own "Specifications" block repeated the theme table below the
  product; hidden where the theme shows one.
- Signed-in RBC/TC header: name replaced by a FontAwesome icon, but Odoo 20
  no longer loads FontAwesome on the website, so only a caret showed. Now a
  Material Symbols icon.
- `#add_to_cart` / `.o_we_buy_now` styling mapped to 20's
  `[name="add_to_cart"]` / `[data-action="buy_now"]`.
- Liber/Globe product page: terms/guarantee/shipping boilerplate (moved by 20
  into a drop zone) and a lone compare button hidden again.
- RBC/TC page headers lost side padding on phones; catalog card buttons
  clipped "Request Quote" on narrow cards.

## Liber Holdings and Liber Industrial look as on Odoo 17 (liber_holdings_theme 20.0.2.4.0, 17 Dec 2026)

| Where | What was wrong | Fix |
|---|---|---|
| Liber Holdings, Liber Industrial | The two sites edited their homepage, footer and header in the Website Builder on 17, so they run on their own page copies. On 17 the Liber homepage, footer, header button and header cart were never on those copies (checked in Odoo's upgrade output: no website copies of them). During the 20 module update Odoo attached them to every edited copy, so both sites switched to the red Liber design that was never live. | `ir.ui.view._create_all_specific_views` override keeps those five add-ons off the Liber websites' own copies on every update and every instance; the 20.0.2.4.0 migration removes the copies already made and turns the "Liber design" stylesheet switch off on the two sites (it never loaded on 17). Homepages, footers and header buttons now match www.liberholdings.com and www.liberindustrial.com. |
| Liber Industrial footer | Products link typed as `/sh` (dead on 17 too). | Same migration points it to `/shop`. |
| RBC Industrial, Tooling Components, Globe Electric | Compared with the live sites: same header, menus, homepage sections and footer. | No change needed. |

### Liber homepages empty on the Odoo.sh test database (Dec 17)

On liberholdings.odoo.com the Liber Holdings and Liber Industrial homepages (views 1805 and 4657) hold Odoo's empty
default homepage, written by OdooBot on Dec 15 18:12 UTC and marked as not edited (`arch_updated` false), while the
go-live backup and the 17 sites still have "We Make Stuff Spin" and "Facility Solutions to Improve Efficiency and
Safety". The red Liber homepage hid this until 20.0.2.4.0 took it off. 20.0.2.4.1 ships both Odoo 17 homepages in
`liber_holdings_theme/data/original_homepages/` and, on every module update, puts them back on a Liber website whose
homepage body is empty, marked as edited so a later website or theme update keeps them. A homepage with any content
is left alone. Tested: emptied both locally, update restored both, a second update changed nothing.

## Full comparison with the Odoo 17 production database (22-23 Dec 2026)

Method: the 11 Dec production 17 export restored under Odoo 17 (with the Kea, Loftspace and Cobalt themes from Odoo's
design-themes repository, which the earlier local checks lacked), next to a fresh copy of Odoo's upgraded database
updated with this repository. Every page of the six websites (166 URLs, English and Spanish) captured on both at 1440
and 390 px and compared; every website view, record rule, automation and option compared between the two databases;
every module's Python read and linted.

| # | Where | What was wrong on 20 | Fix |
|---|---|---|---|
| 1 | Liber Holdings, Liber Industrial | 20.0.2.4.0 switched the Liber stylesheets and scripts off on the two sites ("never loaded on 17"). On the 17 production database they loaded on every website through asset records 349-351 left by an earlier import (`o_liber_footer`, Liber red in the 17 bundle). Uppercase menu, red buttons, catalog styling were lost. | liber_holdings_theme 20.0.2.5.0 switches the design back on; 20.0.2.4.0 no longer switches it off. |
| 2 | All websites with pages edited in the Website Builder | At the end of every module update Odoo 20 attaches each add-on of the updated modules to every edited page copy. On 17 the themes never went through that step. The Liber footer, homepage, header button and cart went onto the edited pages of RBC, TC, Globe and Roger Brown (Roger Brown's "Schedule Call" became "Request a Quote"), the RBC and TC product pages onto Roger Brown's. | `ir_ui_view._create_all_specific_views`: the copies this step creates are removed again when they are Liber design add-ons, or a sibling theme's add-ons on another company's site. Copies made by editing a page are untouched. Existing ones removed by the 20.0.2.4.0 / 20.0.2.5.0 migrations. Replaces the Liber-only removal of 20.0.2.4.0. |
| 3 | Liber Holdings `/website/search` | Prices shown. On 17 two database views (`liber_catalog_no_prices.search_results`, `.autocomplete`) hid them; Odoo 20 removed their anchors. | `product.template._search_render_results_prices` returns no price on Liber Holdings; the two dead views are removed. |
| 4 | Shop on every website | Odoo 17's grid/list switch and remembered layout are gone in 20. RBC and TC opened in the list layout (part-number table) on 17, the card grid on 20; their tables only showed with the 17 class `o_wsale_layout_list`. | liber_holdings_theme `templates_shop_layout.xml` + `shop_layout.js`: the switch next to Sort by, the 17 session key and route `/shop/save_shop_layout_mode`, the 17 class on `#products_grid`. RBC/TC 20.0.1.4.0 set their default to Odoo 20's list layout. `shop_layout.css`: the product column shrinks next to the filter panel (17: col-lg-9). |
| 5 | Product pages, all websites | Search box (17 "Search Box") off: Odoo 20 has it as "Searchbar On Product Page", left off by the upgrade. | Switched on by 20.0.2.5.0. |
| 6 | Product pages, all websites | Share buttons (17 "Share Buttons") gone: no such option in Odoo 20. | `liber_holdings_theme.product_share_buttons`, same snippet and settings as 17. |
| 7 | Product pages of Liber, Liber Industrial, Globe, Roger Brown | The short (sales) description under the title is not printed by Odoo 20. | `liber_holdings_theme.product_short_description` (RBC/TC print it in their own block). |
| 8 | Tooling Components product pages | Terms / 30-day guarantee / shipping lines missing: the upgrade moved them into the new product-details area only for websites whose (unused) copy of the option was on. | TC 20.0.1.4.0 gives the site the same text and translations as the others. |
| 9 | Globe product pages | Title at 20 px instead of 32 px: Odoo 20 gives it the class `h3`, which the theme sizes for section headings. | Globe CSS: `#product_details h1.h3 { font-size: 2rem }`. |
| 10 | Liber News page | Blog cards without date and blog, titles cut to one line: Odoo 20's card shows them only when the section carries `data-custom-template-data`. | 20.0.2.5.0 adds the setting (date and blog on, as the 17 card); Liber CSS lets the title wrap. |
| 11 | Code | Unused since before 17.0.2: menu, page and contact rebuild helpers, cart/quote helpers, category SEO seeding (`product_public_category.py`), login helpers; two website flags (`x_tooling_*`) that never existed; repeated Liber site checks; unused imports. | Removed; templates use `website.is_liber_site`. No behaviour change. |

Checked and left as is (not regressions): empty shop categories are hidden by Odoo 20 (RBC/TC Fluid Power, Mold
Components, Press Die Components have no products for those sites); Odoo 20's blog card puts the author under the text;
the blog options the upgrade switched off would show a sidebar 17 never showed; the PO Chatter automation stays
archived (no action); Globe's three Knowledge Base notes are unpublished in the 11 Dec export but published in the
older upgraded copy (data); the header sub menus that open since 9ca89b8 were dead links on 17.

Tests: 53 module tests pass on a real-data copy (2 new in liber_holdings_theme: search prices, add-on copies); flows
as before (failures only where a company has no BoM or employee, and the two known data items: Roger Brown's archived
.3 Accounts Payable, the employee contact under Roger Brown Co).
