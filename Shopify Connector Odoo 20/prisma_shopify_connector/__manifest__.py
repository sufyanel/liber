{
    'name': 'Shopify Connector',
    'version': '20.0.2.0.0',
    'category': 'Sales/Sales',
    'summary': 'Orders, products, customers, stock, prices, shipments and payouts between Shopify and Odoo',
    'description': """
Connects one or more Shopify stores to Odoo through the Shopify GraphQL Admin API.

A setup assistant connects a store in five steps and checks the app scopes. Orders come in
as sales orders with taxes, discounts, shipping and payment handled per gateway, routed by
rules you set (warehouse, team, workflow, hold). Products, customers, stock, prices,
shipments, refunds, returns and Shopify Payments payouts are kept in step. Shipping methods,
taxes and any extra field can be mapped without code. Dashboards, analysis views and a PDF
sales summary show how each store sells. Every failure waits in a queue with its reason and
fix, and every schedule and limit can be changed in Settings.
""",
    'author': 'Prisma Consulting',
    'website': 'https://www.prismaconsults.com',
    'license': 'OPL-1',
    'depends': ['sale_management', 'sale_stock', 'stock_delivery', 'account'],
    'data': [
        'security/security.xml',
        'security/ir.access.csv',
        'data/product_data.xml',
        'data/ir_cron.xml',
        'views/shopify_store_views.xml',
        'views/shopify_job_views.xml',
        'views/shopify_binding_views.xml',
        'views/shopify_stock_views.xml',
        'views/shopify_payout_views.xml',
        'views/shopify_report_views.xml',
        'views/product_views.xml',
        'views/sale_order_views.xml',
        'views/stock_picking_views.xml',
        'wizard/shopify_export_wizard_views.xml',
        'wizard/shopify_wizard_views.xml',
        'report/sales_summary.xml',
        'views/shopify_settings_views.xml',
        'views/menus.xml',
    ],
    'uninstall_hook': 'uninstall_hook',
    'installable': True,
    'application': True,
}
