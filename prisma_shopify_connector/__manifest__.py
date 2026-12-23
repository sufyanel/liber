{
    'name': 'Shopify Connector',
    'version': '20.0.3.0.0',
    'category': 'Sales/Sales',
    'summary': 'Orders, products, customers, stock, prices, shipments and payouts between Shopify and Odoo',
    'description': """
Connects one or more Shopify stores to Odoo through the Shopify GraphQL Admin API.

Connect a store by typing its address and approving the app in Shopify; Odoo is back with the
store connected and nothing imported until you switch sync on. Orders come in as sales orders
with taxes, discounts, shipping and payment handled per gateway, routed by rules you set
(warehouse, team, workflow, hold). Products, customers, stock, prices, shipments, refunds,
returns, cancellations and Shopify Payments payouts are kept in step. Shipping methods, taxes
and any extra field can be mapped without code. Every option of every store is in Settings.
Dashboards, analysis views and a PDF sales summary show how each store sells, and every
failure waits in a queue with its reason and fix.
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
        'views/oauth_templates.xml',
        'views/menus.xml',
    ],
    'uninstall_hook': 'uninstall_hook',
    'installable': True,
    'application': True,
}
