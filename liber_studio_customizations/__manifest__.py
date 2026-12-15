{
    'name': 'Liber Studio Customizations',
    'summary': 'Studio and manual back-office customizations of the Liber group, kept in the repository',
    'description': """
Everything that was added to the Liber database from the front end (Odoo Studio, Settings > Technical) and
belongs to the back office, packed by app so it is versioned, reviewed and upgraded like any other module:

* Accounting: Studio fields on invoices and journal items (restocking fee), invoice / bill / journal entry
  lists, analytic account form and list, the Restocking Fee button (now Python).
* Purchase: the four Studio date fields and the purchase order list.
* Inventory: "Customer of" on transfers, transfer form, stock move and move line lists, responsible-person
  automations per company.
* Sales: quotation list (Creation Date kept from 17), website order notification automation.
* Products: Variant Sales Description, SEO Description field, product form / list tweaks, product actions.
* Documents: variant brand and description on delivery slips, invoices and quotations.

The records keep their ids: installing the module adopts the existing records instead of creating copies.
Business rules that users maintain in the front end (automations, their e-mail template) are loaded once
(noupdate) so later edits in Odoo are never overwritten by an update.
""",
    'version': '20.0.1.0.0',
    'category': 'Customizations',
    'author': 'Axiom World',
    'website': 'https://axiomworld.net',
    'license': 'LGPL-3',
    'depends': [
        'account',
        'analytic',
        'base_automation',
        'mail',
        'product',
        'purchase',
        'purchase_stock',
        'sale_management',
        'sale_stock',
        'stock',
        'stock_landed_costs',
        'website_sale',
        # the product form tweak below hides a field of this module
        'liber_website_customizations',
    ],
    'data': [
        'views/accounting_views.xml',
        'views/purchase_views.xml',
        'views/inventory_views.xml',
        'views/sales_views.xml',
        'views/product_views.xml',
        'views/technical_views.xml',
        'views/document_templates.xml',
        'data/product_actions.xml',
        'data/automations.xml',
    ],
    'pre_init_hook': 'pre_init_hook',
    'installable': True,
    'auto_install': False,
}
