
## 17.0.1.62 - shop sidebar restructure (fixes the import errors)
The filter panel is a standalone template; liber_holdings_theme 17.0.1.62 is the single owner of the shop sidebar and shows the right panel per website. Themes no longer replace the sidebar themselves, so their imports cannot fail on it in any order. Upgrading an existing install: run prepare_theme_upgrade.py before and after importing.

## 17.0.1.63 - self-healing import
Imports from the frontend in any order and on any database state: a preflight switches off old Liber group shop views (site copies included) and restores edited Odoo shop views before the module's views load; a postflight switches the new shop view back on. Product pages no longer need Liber's Python code. Tested on a production-like database (old versions, edited Odoo view, 3 shop site copies, a leftover view) in both import orders: all four imported, every website's home, shop and product page 200, 0 errors.

## 17.0.1.65 - import can no longer be stopped by a live-edited page
The About page timeline rebuild (a one-time migration already applied) no longer runs on import; it stays available under Website > Configuration > Liber: rebuild history timeline. The content corrections and company link steps now write each page inside a savepoint: a page that no longer matches is left unchanged and logged, and the import carries on. Frontend asset cleanup and cache clearing can no longer stop an import either.

## 17.0.1.66
- Checkout no longer jumps to Spanish: an inline script in every page head keeps the language cookie in step with the language on screen (and clears stale copies on the bare domain).
- Account menu (all sites): My Orders, Quotations, Invoices, Account details and address under the customer name; Spanish labels.
- Printing: quote forms, the blog quote call to action and chat are left out.

## 17.0.1.67
- Portal for customers on every site: account menu with My Orders, Quotations, Invoices, Addresses, Account details, Login and security, Payment methods; Addresses card on My Account; new My Addresses page (company, billing and delivery addresses, own company only). Spanish labels.
- The raw SEO description printed by liber_website_customizations is hidden from the Liber theme, so that module never needs an update.

## 17.0.1.68
Every click keeps the language of the page it was made on (all websites): internal links without a language prefix get the page's language at click time, so Odoo serves that language and resets the cookie on the server. Fixes Checkout jumping to Spanish even when the language cookie cannot be corrected from the page (HttpOnly cookie, cached page) and in developer mode.

## 17.0.1.69
- Chrome's own Translate button: when a visitor translates a page into a language the site has, the real page in that language opens (language switch, links and checkout follow).
- Sign in and the customer name look and align the same on every site; Liber sites lose the grey outlined pill; long names are shortened; Globe's account control fits on 1280 to 1920 px screens; Tooling Components' menu no longer overlaps its badges when signed in.

## 17.0.1.70
- Header account, print and SEO-text styles moved inline into the page head (database), so they apply on production even though the repository holds an older copy of this module's static files.
- Long customer names or emails: shortened on wide screens; on RBC and Tooling Components below 1500 px a user icon opens the same menu, so Contact never runs into the badges or the quote button.

## 17.0.1.71
- Sign in no longer switches to Spanish: the website login, sign-up and password reset pages, and every form (sign in, search ...), now keep the page language; backend addresses are untouched.
- When the language cookie cannot be read or is stale, the page has Odoo reset it on the server once per tab, so background requests and script redirects follow the page language too.
- Tested: full sign-in journey (Sign in, wrong password, sign in, logout) stays in English or Spanish on RBC and TC; 90 header and footer clicks on all five sites in both languages, none in the wrong language.

## 17.0.1.72
- Portal menu links, the Addresses card and the header/language fixes are attached to every website's edited copy of the user menu, My Account and the layout (Website Builder copies never receive later additions); never twice.
- Links or forms pointing to the same site under its other address (www. or not) stay on the address in use, so the visitor keeps their login.
- Import no longer deletes and re-creates the Liber Holdings Shop menu (an obsolete rule); its id stays the same and pages keep working right after an import.

## 17.0.1.73
- Website > Configuration > Liber: diagnose portal and header: re-attaches the portal fixes, then reports per website the installed theme versions and whether the live header (its own edited copy if any) has the user menu and Sign in, and whether the menu links, Addresses card, language script and header styles are present.
- Website > Configuration > Liber: reset edited header: archives a website's edited header copy that lacks the user menu (Website Builder edits freeze a header), so the current theme header with Sign in and the customer menu is used again. Archived, not deleted.

## 17.0.1.74
- All Liber tools moved to Website > Configuration > Liber tools (they were in the Website app's top bar, off-screen on most displays): diagnose portal and header, reset edited header, fix company links, rebuild history timeline, fix menu order, rebuild stylesheet.

## 17.0.1.75
- Customer account menu built in the page on every site whatever header template a site uses (fixes Tooling Components): missing entries (My Orders, Quotations, Invoices, Addresses, Account details, Login & security, Payment methods) are added; a header without a customer menu gets one (signed in) or a Sign in link (signed out). Never duplicates entries.
- Portal users see only their own company's invoices, bills and orders: Odoo's portal rules matched followers; they now match the customer (lists, counters and direct links). Originals saved; Website > Configuration > Liber tools > restore Odoo's portal access rules.

## 17.0.1.76
- Customer menu on sites whose header shows a fixed Login link (Tooling Components): the script asks Odoo whether the visitor is signed in and, if so, replaces that Login link with the customer menu (all entries); signed-out visitors keep Login.

## 17.0.1.77
- Liber tools > Website speed check (reports background jobs running more often than hourly, third-party scripts in each site's custom code, edited page copies, views extending every page, stored page bundles, catalog and pricelist size) and Website speed tune (translation jobs run nightly instead of every few minutes, original schedule saved with a restore action; page bundles rebuilt). Content is never changed.
- The head script marks that it built the customer menu, so the theme fallback (Tooling Components 17.0.8.6.5) only acts when it could not.

## 17.0.1.78
- Fixes '403 - Access to unauthorized or invalid companies' for website visitors: each website's visitor (public) user is given the company of the websites that use it (several websites sharing one public user, or a website moved to another company, left it outside). Runs on import; also Liber tools > fix website visitor access. Company access is only added.
- Diagnose portal and header also checks each website's visitor user company.

## 17.0.1.79
- Customer account menu in its own head script, independent of the language script (whose early exit on an unexpected page language also skipped the menu).
- Sign in switched back on for the shop websites (RBC, Tooling Components, Globe) when it was turned off in the Website Builder header options; Liber tools > show Sign in on every website for the others. Diagnose checks the Sign in switch per website.

## 17.0.1.80
- Shop 403 ('unauthorized or invalid companies') fixed without Python: every customer (portal) account and the sign-up template get the companies of all group websites (on import, daily, and Liber tools > customers can shop on every group website). Customers still see only their own company's documents (portal rules).
- Diagnose shows whether liber_portal_own_documents' Python fix is active (installed by import = not active) and lists staff accounts missing a website company.

## 17.0.1.81
- Diagnose recognises liber_portal_own_documents 17.0.2.x (importable, data-only).

## 17.0.1.82
- The customer account control is checked for actual visibility on screen. When a header carries it but hides it (custom CSS, or the header row overflowing so the last item is clipped - Tooling Components), a compact account control is pinned at the top right of the page: Sign in for visitors, the full customer menu for signed-in users. Sites where it is visible are unchanged.

## Odoo 20 ready server actions (December 2026)
Same code now runs on Odoo 17 and Odoo 20 (no change in behaviour on Odoo 17):
- System Parameters are read and written through the record (get_param/set_param were removed in Odoo 20).
- No registry.clear_cache (removed in Odoo 20; Odoo clears its own caches when views and assets change).
- Menu actions log with _logger instead of log(): log() commits on its own connection, which the Odoo upgrade test forbids.
- website.assets is used when web_editor.assets no longer exists (Odoo 20), same save_asset call.
- Users group field: group_ids (Odoo 19+) or groups_id; record-rule domain field: domain (ir.access, Odoo 20) or domain_force.
Note: importing this module on Odoo 20 itself still needs a port (version 20.0, groups_id in XML records, page templates).

- Sync Vendor Prices: vendor price unit read from uom_id (Odoo 20), product_uom_id (19) or product_uom (17); unit conversion through Odoo's own method (Odoo 20 reversed the unit factor); margin rule type markup (Odoo 20) or formula (17).
