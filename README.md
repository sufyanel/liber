# Liber Holdings – Odoo 20 custom modules

Odoo.sh repository for Liber Holdings (Odoo 17 → 20). Every custom module is a regular repository module:
nothing has to be installed through **Apps > Import Module** any more.

## Contents

| Path | What |
|---|---|
| `<module>/` (26 folders) | Odoo 20 custom modules, loaded by Odoo.sh from the repository root |
| `GO_LIVE_RUNBOOK.md` | Go-live steps and checks (rehearsed on the real upgraded database) |
| `PORTING_STATUS.md` | Module-by-module status, decisions for Dale, what to check on staging |
| `FINDINGS.md` | Every Odoo 17 → 20 change found and how it was handled |
| `porting/tools` | Go-live scripts (`retire.py`, `golive.sh`) and porting helpers |
| `porting/tests` | Functional test scripts (run in `odoo-bin shell`) |
| `porting/stubs` | Test-only stand-in for the enterprise `account_budget` module – **never deploy** |
| branch `database` | `golive/`: the database after the go-live steps (every module from this repository); `upgraded/`: Odoo's upgrade output. Odoo backup zips split in parts – see that branch's README |

## Modules

| Module | Was in 17 | Notes |
|---|---|---|
| asset_number_customization | repository | |
| axiom_income_statement | **imported** | now a repository module |
| axiom_invoice_comparison | **imported** | now a repository module; Odoo 18+ budgets |
| compliance_governance_dashboard | **imported** | now a repository module: Axiom's 20.0.5.8.0 build (group members restored by its migration) |
| cold_customer_auto_tracker | repository | owns the cold-customer flag (rolling 12 months) |
| cold_customer_tracker | repository | wizard on top of the auto tracker |
| globe_electric_theme | **imported** | now a repository module |
| liber_account_hierarchy | new | replaces `account_parent` (Odoo 20 native parent accounts) |
| liber_customization | repository | |
| liber_holdings_theme | repository | per-website "Liber design" switch |
| liber_site_patches | **imported** | rebuilt from the database (same xml ids) |
| liber_report_company | new | Delivery slips and expense reports print the document's own company (Odoo 20 prints the current company when several are selected) |
| liber_studio_customizations | new | Studio and manual back-office customizations packed by app (fields, views, automations, document lines) |
| liber_variant_matching | repository | |
| liber_website_customizations | repository | |
| mail_mass_mailing_deliverability | repository | |
| mail_multicompany | repository | |
| multiple_order_confirm | repository | also replaces `bulk_sales_order_confirmation` |
| product_variant_combination_fix | repository | |
| rbc_industrial_theme | **imported** | now a repository module |
| rbc_interchange_rfq | **imported** | now a repository module (applies to the RBC pilot page only) |
| threshold_report | repository | |
| threshold_report_ap_import | repository | |
| threshold_report_dashboard | repository | |
| tooling_components_theme | **imported** | now a repository module |
| website_blog_auto_translate | repository | |

The previously imported modules switch to repository modules by themselves: each one's migration sets
`imported = false` during the update, so Odoo reads its code from this repository from then on.

**Retired at go-live, automatically during the normal update** (migration of liber_customization 20.0.1.1.0):
account_parent, bulk_sales_order_confirmation, tc_bordignon_images, liber_website_fix, liber_odoo20_action_fix. The Apps
entries of liber_email_templates and liber_portal_own_documents (imported, uninstalled in 17) are removed. The same
update installs liber_account_hierarchy, liber_studio_customizations and liber_report_company. No shell step is needed on Odoo.sh.

**Not in this repository:**

- `studio_customization`: Odoo Studio's own module record. Its fields, views and the automations made in 17.0 are now
  owned by liber_studio_customizations; Studio keeps working and stores new changes there as usual.

## Deploy

Follow `GO_LIVE_RUNBOOK.md`. No `-u all` on production without 24 h notice and Dale's written approval.

## Architecture rules (Odoo 20)

- No data file runs a server action on update (`<function ... run>`). One-time fixes are `migrations/<version>/`
  scripts; admin tools are server actions that only run when clicked (Website > Configuration > Liber tools).
- Translations ship as `i18n/es_MX.po` (loaded by Odoo on update), not as scripts.
- Business logic in Python (login aliases, restocking fee); user-maintained rules (automations, their templates) are
  loaded once (`noupdate`) so updates never overwrite edits made in Odoo.
- Every version bump that changes data ships a migration when existing records must change.
