# Compliance & Governance Dashboard

Continuous controls monitoring for Odoo 20.

The module runs a set of automated checks (controls) against your Odoo data and shows the result on
dashboards per area: inventory, manufacturing, sales, procurement, finance, master data and user access.
Each control can be opened to see the exact records that break it.

## Key ideas in one minute

- **Control**: a question Odoo checks on your live data, for example "are manufacturing orders late?". It lists
  the records that break it.
- **Needs action / OK**: a control needs action when it flags more records than it allows (usually 0).
- **Risk level** (High, Medium, Low): how serious a failing control is. High counts 5 points in the score,
  Medium 3, Low 1 (Settings).
- **Score**: the share of controls that are OK, weighted by risk, per area and for the company.
- **Value at risk**: the money in the flagged records, in company currency.
- **Area**: a group of controls with its own dashboard (Inventory, Manufacturing, Sales...). You can add your own.
- **Library**: extra ready-made controls, switched off to keep things simple. The Advisor tells you which ones
  would find something in your data.

## Features

- 40 standard controls plus 17 optional ones in the control library
- Weighted compliance score per area and for the whole company, compared with a target
- Drill-down from every figure to the records concerned
- Custom controls built with a domain filter, without code
- Thresholds, tolerances, risk levels and responsible person per control
- Follows the company switcher: every figure covers the companies you have selected, with amounts converted to the
  current company's currency and product costs taken per company
- Filters on every dashboard: period, customer/vendor, salesperson/buyer, warehouse, product category, plus a
  search box and control filters (risk level, responsible). Scores, lists, charts, Excel and the report follow them
- Search and group by company, area, control, document type and risk level in Discrepancies, Control History and
  Score History
- Daily history, "as of date" view and score trend
- Discrepancy register, Excel export and a printable audit report
- Advisor that proposes controls and risk levels based on your data
- Optional AI suggestions (Odoo AI, OpenAI-compatible services, Anthropic, Google Gemini)
- Fully dynamic menus: Dashboards and Discrepancies are generated from your areas, dashboards and controls

## Requirements

Odoo 20, Community or Enterprise. Only base Odoo is required: Automation Rules (base_automation) is installed as a
dependency.

The checks adapt to the apps you use:

- General checks (users and access rights, two-factor authentication, duplicate tax IDs, shared bank accounts)
  work on any database.
- Inventory, Manufacturing, Sales, Purchase and Accounting checks, areas, menus and drill-down lists appear only when the
  corresponding app is installed. Install an app later and its checks appear after *Refresh* (or within the hour).
- Each area and control lists the apps it needs in *Required Apps* (technical names, e.g. `account, purchase`).

## Installation

The module contains no Python code, so it can be installed in two ways.

**Odoo.sh / on-premise**

1. Add this repository (branch `20.0`) to your addons path, or as a submodule on Odoo.sh.
2. Update the apps list.
3. Install *Compliance & Governance Dashboard*.

**Odoo Online**

1. Zip the `compliance_governance_dashboard` folder.
2. Go to Apps > Import Module and upload the zip.

## Upgrading

- **Odoo.sh / on-premise:** update the repository, then upgrade the module (or restart with `-u compliance_governance_dashboard`).
- **Odoo Online:** Apps > Import Module with the new zip, **leaving "Force init" unticked**. "Force init" reloads every
  shipped record as on a first install and would reset your settings, renamed dashboards and tuned controls.
- Upgrades keep your own areas, controls (created on screen or imported), owners, policies, targets, settings,
  history and suggestions. A normal page reload is enough to load the new version; no hard refresh is needed.

## Configuration

Open Compliance > Configuration > Settings. The *Getting started* list shows what is still missing
(user access, control owners, daily history, AI service) with a button for each item.

Access groups:

- **Compliance / Viewer**: sees the dashboards and opens the flagged records.
- **Compliance / Manager**: changes thresholds, owners, targets and creates controls.
  Settings administrators are managers automatically.

## Usage

- Compliance > Dashboards: one tab per area, click any figure to open the records. "How to read this page" on
  top of every dashboard explains the figures.
- Compliance > Discrepancies: all flagged records, per area.
- Compliance > Controls: every switched-on control; remove the *Switched on* filter to see the library.
  Managers tune or add controls here.
- Compliance > Reporting: Advisor, score history and control history. Print report and Export to Excel are
  buttons on top of every dashboard.
- Compliance > Configuration: areas and dashboards, settings. Frameworks and AI models are listed in
  developer mode (they can also be opened from a control or from Settings).

### Menus

Dashboards and Discrepancies are generated from the data; no menu is hard-coded per area or control.

- Every dashboard gets an entry under Dashboards and every area an entry under Discrepancies.
  Settings > Menus > *Control menus* can add one entry per control again.
- *Hide from menus* on a dashboard, area or control removes its entries without deleting anything.
- Settings > Menus > *Control menus*: every active control, only controls that need action, or areas only.
- The *Visible to groups* of an area also applies to its menus.
- Menus follow every save (name, area, order, visibility), Refresh, and an hourly job.
  *Rebuild menus now* in Settings applies everything at once.
- Print report / Export to Excel: from the buttons on top of every dashboard.

## Notes

- AI suggestions are off by default; the "Suggest with AI" buttons appear once a manager switches them on in
  Settings. AI services other than Odoo AI are called from the browser with the key of the AI model.
  Use a key with a spending limit.
- Odoo 20 treats a contact as a company only when it has a valid Tax ID. The tax ID and contact
  controls therefore consider a partner with contact persons as a business partner.

## Changelog

- 5.8.0: Dashboards follow the company switcher: pick one company or several and every control, score, list, aging, stock age, Excel export and report is recalculated for them (amounts in the current company's currency, product costs per company, history added up per company). New filter bar on every dashboard: search box, Filters dialog (period, customer/vendor, salesperson/buyer, warehouse, product category, risk level, responsible) and removable filter chips; drill-down lists open with the same filters and keep Odoo's own search and filters. Discrepancies, Control History and Score History can be searched and grouped by company. Fixes: manufacturing cost swings no longer stop "Sold below cost" from being checked; purchase approval is checked per company. Clicking a control that cannot be checked (for example expiry dates switched off) explains why in a message instead of an error window.
- 5.7.1: Every link opens what it shows. A product in "Largest slow & dead stock" opens that product; a work centre opens its form. Rows in findings lists open the document you work on: the sales or purchase order for an order line, the invoice or entry for a journal item or bank line, the product for a stock line. Discrepancy rows open the document directly. Control History rows open the control; Score History rows open that dashboard as of that day. Empty finance lists no longer show faded sample rows. The breadcrumb no longer starts with "Unnamed".
- 5.7.0: Manufacturing area (needs the Manufacturing app): late manufacturing orders, manufacturing cost swings, work centres below their efficiency target, and a work-centre panel (OEE vs target, utilisation, open work, late work orders). Inventory: "Slow-moving & dead stock" is switched on and the Inventory dashboard shows stock age (moving, slowing, slow-moving, dead) with the largest idle items. Simpler set-up: one Discrepancies entry per area, Controls as a main menu, duplicate menus removed, six overlapping controls moved to the library (only when nobody is responsible for them), Advisor limited to material suggestions, AI buttons hidden until AI is switched on, "How to read this page" on every dashboard, technical fields in developer mode. Applied once on upgrade; every setting can be changed back.
- 5.6.2: Suggestions: decisions are remembered (the Advisor no longer reopens accepted or dismissed suggestions), every open suggestion can be accepted, newer AI answers replace older open ones cleanly, repeated AI advice is skipped; accepting works for users without an email address on Odoo 17/18.
- 5.6.1: Upgrades keep client data (custom and imported controls are never deleted; renamed dashboards, targets and edits are kept). No sample content on fresh installs; AI suggestions are off until a manager switches them on.
- 5.6.0: No hard dependency on Accounting, Sales, Inventory or Purchase; checks, areas, menus and drill-down lists follow the installed apps.
- 5.5.1: Fix fresh installation (Settings button referenced an action loaded later).
- 5.5.0: Fully dynamic Dashboards and Discrepancies menus, controllable from the screens; old fixed menus are migrated automatically.
- 5.4.1: Drill-down lists readable without Inventory rights; Odoo 20 access fixes for invoice lines; audit report independent from every company layout (no grey cells, no header overlap with Folder/Bubble layouts), aligned record grid.
- 5.4.0: Odoo 17, 18, 19 and 20 versions; reworked audit report layout.
- 5.3.0: AI model register, smart buttons on controls, automatic menus for new controls and areas.
- 5.2.0: Advisor, AI suggestions, "as of date" view, Excel export.

## License

LGPL-3. See the LICENSE file.

## Maintainer

Axiom World - https://www.axiomworld.net
