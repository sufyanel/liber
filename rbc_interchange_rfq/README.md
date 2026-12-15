# RBC Part Interchange RFQ fix (Odoo 17) - 17.0.3.0.0

Cause (Odoo.sh log): Google answered "browser-error" (its script could not finish the check in the browser).
Odoo does not know that code and reports it as "Suspicious activity detected by Google reCaptcha".
Google's advice for browser-error is to run the check again.

## Install
Apps > Import Module > rbc_interchange_rfq_17.0.3.0.0.zip > Import. Nothing else to do.

## What the import changes (pilot page only: view 7451, /part-interchange, unpublished)
A backup of the page is saved first (attachment on view 7451). Then:
1. Google's check runs in a hidden frame of a plain page from the same site (an Odoo description page with no
   scripts), so other scripts on the RBC pages (tag manager, chat widget, a second reCAPTCHA) cannot break it.
   Odoo's own method is the fallback; up to three tries. Odoo checks the token before creating anything, so
   tries cannot create two leads. If every try is refused, the message ends with technical details.
2. Lead title follows the part number: "QA — RBC Interchange — 2BK100QT".
3. Lead owner Carlos Ramirez, team Sales (Carlos's team); the lead company is RBC Industrial LLC.
4. After success, "Open in CRM" opens the lead with RBC Industrial LLC selected.
Kept as is: the Check part lookup and its texts, RFQ details, the rest of the page.
Not touched: reCAPTCHA settings and threshold, other pages and websites, Tooling Components, theme layout.
Summary of the run: Settings > Technical > System Parameters > rbc_interchange_rfq.status.
If the page is not exactly as expected, the import stops and changes nothing; the server log line starting
with "RBC Interchange RFQ fix" gives the reason.

## Undo
Settings > Technical > Views > 7451 > Action > "RBC pilot: restore original form" (page back exactly as before).
Uninstalling the module alone keeps the fixed page.

## Odoo 20 ready server actions (December 2026)
Same code now runs on Odoo 17 and Odoo 20 (no change in behaviour on Odoo 17):
- System Parameters are read and written through the record (get_param/set_param were removed in Odoo 20).
- No registry.clear_cache (removed in Odoo 20; Odoo clears its own caches when views and assets change).
- Menu actions log with _logger instead of log(): log() commits on its own connection, which the Odoo upgrade test forbids.
- website.assets is used when web_editor.assets no longer exists (Odoo 20), same save_asset call.
- Users group field: group_ids (Odoo 19+) or groups_id; record-rule domain field: domain (ir.access, Odoo 20) or domain_force.
Note: importing this module on Odoo 20 itself still needs a port (version 20.0, groups_id in XML records, page templates).
