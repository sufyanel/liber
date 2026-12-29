# liber_account_hierarchy (replaces account_parent)

| | Odoo 17 (account_parent, O4ODOO) | Odoo 20 |
|---|---|---|
| Parent account | `account.account.parent_id` (module field) | **native** `parent_id` / `parent_path` (same column, kept by the upgrade) |
| Header accounts | account type `view` | upgrade converted them to **Off-Balance Sheet**; no postings on any of the 238 |
| Hierarchy screen | module's COA wizard + PDF/XLS | native: *Accounting > Configuration > Chart of Accounts* is indented by level |
| Balances by date, hierarchy subtotals | module report | enterprise *Trial Balance / P&L / Balance Sheet* -> option *Hierarchy and Subtotals* |

## Go-live steps (production, after the Odoo 20 upgrade)
1. `account_parent` is not in the 20.0 branch. Uninstall it (odoo shell):
   `env['ir.module.module'].search([('name','=','account_parent')]).button_immediate_uninstall()`
   It only removes its own wizard, menus, views and the `view` type value; `parent_id`/`parent_path` are owned by core `account` and stay.
2. Install `liber_account_hierarchy`; it links the accounts on install.
3. Re-run any time: *Accounting > Configuration > Accounting > Rebuild Account Hierarchy* (keeps links set by hand).

## Rule
`01.1.100` (last segment ending 00) heads `01.1.1xx`; `01.1` heads `01.1.*`; `01` heads `01.*`; longest match wins, per company; only Off-Balance accounts act as headers.

## Result on the upgraded Liber data (rehearsal, 12 Dec 2026)
All 1,211 accounts are in the tree (1,170 linked; the 41 others are the top sections 01-06 of each company).

| Case | Rule | Real data |
|---|---|---|
| Dotted codes | longest matching section header | 887 accounts |
| Section code used by a posting account | that account heads the section (Odoo 20 allows it; nothing recoded) | Tooling "06 .4 Expenses" (3,676 lines) heads 06.1 / 06.2 |
| Section missing in a company | created as Off-Balance, named like the other companies | Liber Holdings "01 .1 Asset" |
| Odoo-style numeric codes (121000, 1121xx, 9999991.dup1...) | deepest header shared by the company's dotted accounts of the same type, else the section of the type (Asset, Liability, Equity, Income, Cost, Expenses) | 280 accounts |

For Dale (accounting review, nothing changed): 23 accounts are typed differently from the range their code sits in, e.g.
credit cards and Stellar loans coded 01.1.1xx (Cash & CE), Ebay/Paypal fees 01.1.206/207, Prepayments 02.1.204 in every
company. The tree follows the codes, as account_parent did on 17.0.
