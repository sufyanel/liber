# -*- coding: utf-8 -*-

{
    'name': 'Liber customization',
    'description': """Liber Customization""",
    'version': '20.0.1.2.2',
    'author': 'Adnan khan/Axiom World Team',
    'company': 'Axiom World Pvt. Ltd.',
    'maintainer': 'Axiom World Pvt. Ltd.',
    'website': 'https://axiomworld.net',
    'license': 'AGPL-3',
    'depends': [
        'base',
        'product',
        'stock',
        'sale_management',
        'contacts',
        'account',
        # Odoo 20 go-live: installed automatically by the update of this module
        'liber_account_hierarchy',
        'liber_studio_customizations',
        'liber_report_company',
    ],
    'data': [
        'security/security.xml',
        'report/sale_report_templates_ext.xml',
        'report/delivery_slip_inventory.xml',
        'report/invoice_report.xml',
        'report/product_label_layout_report_ext.xml',
        'report/report_delivery_slip_ext.xml'

    ],
    'installable': True,
    'auto_install': False,
}
