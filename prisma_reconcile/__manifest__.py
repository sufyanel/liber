{
    'name': 'Reconciliation Workbench',
    'version': '20.0.1.5.0',
    'category': 'Accounting/Accounting',
    'summary': 'Find out why two numbers do not agree: compare any balances, reports, models, files or other '
               'databases by key, period and tolerance, explain every difference and sign it off',
    'description': """
Reconciliation Workbench
========================
Compare any two or more sources and see, line by line, what agrees and what does not.

* Sources: any Odoo model (grouped in the database or record by record with a context), journal items with
  account, journal and code filters, uploaded CSV or Excel files, SQL queries, another Odoo database, or an
  expected value
* Keys of up to several parts with normalisation, value mapping and period buckets
* Several measures per comparison (amount, quantity, count), each with its own tolerance
* Balance mode, total mode and transaction matching (one to one, many to one, one to many) with rules
* Drill down to the records behind every number
* The records behind each difference paired across both sides (same reference, splits, several for one,
  totals against their records), with what differs in words, approve, reject, Find a Match and memory
* Explainers that look for the usual causes and explain differences automatically
* Reasons, notes, owners, preparer and reviewer sign-off, auto-certification and re-check after approval
* Scheduled runs, alerts, history, PDF working paper and Excel export
* Draft adjusting entries from differences
* Ready-made recipes: stock vs ledger, receivables and payables sub-ledger vs control account, sales vs P&L,
  invoiced vs delivered, GRNI, bank, payment providers, POS, payroll, assets, tax, intercompany, timesheets,
  budgets, trial balance files, channel stock and more
""",
    'author': 'Prisma Consulting',
    'website': 'https://prismaconsults.com',
    'license': 'OPL-1',
    'depends': ['mail', 'account'],
    'external_dependencies': {'python': ['openpyxl', 'xlsxwriter']},
    'data': [
        'security/recon_security.xml',
        'security/ir.access.csv',
        'data/recon_data.xml',
        'wizard/recon_assistant_views.xml',
        'views/recon_config_views.xml',
        'views/recon_source_views.xml',
        'views/recon_comparison_views.xml',
        'views/recon_run_views.xml',
        'views/recon_suggestion_views.xml',
        'wizard/recon_wizard_views.xml',
        'report/recon_report.xml',
        'views/res_config_settings_views.xml',
        'views/recon_menus.xml',
        'views/recon_align_views.xml',
    ],
    'assets': {
        'web.assets_backend': ['prisma_reconcile/static/src/scss/recon.scss'],
    },
    'images': ['static/description/banner.png'],
    'application': True,
    'installable': True,
}
