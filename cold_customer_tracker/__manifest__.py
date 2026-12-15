{
    "license": "LGPL-3",
    "name": 'Cold Customer Tracker',
    'version': '20.0.1.1.0',
    'author': 'Axiom World',
    'category': 'Sales',
    'summary': 'Track customers with no invoices in date range',
    'depends': ['contacts', 'account', 'cold_customer_auto_tracker'],
    'data': [
        'security/ir.access.csv',
        'wizard/cold_customer_wizard_views.xml',
    ],
    'installable': True,
    'auto_install': False,
}
