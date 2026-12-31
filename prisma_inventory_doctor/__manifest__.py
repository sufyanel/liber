{
    'name': 'Inventory Doctor',
    'version': '20.0.2.0.0',
    'summary': 'Find out why a transfer will not validate and fix it in one click',
    'description': """
Inventory Doctor explains stuck receipts, deliveries and internal transfers in
plain words, offers safe fixes, repairs broken reservations, shows where stock
really is, explains which route and rule Odoo will use, and keeps a dashboard of
everything that is stuck.
""",
    'category': 'Supply Chain/Inventory',
    'author': 'Prisma Consulting',
    'maintainer': 'Prisma Consulting',
    'website': 'https://www.prismaconsults.com',
    'support': 'ceo@prismaconsults.com',
    'license': 'OPL-1',
    'price': 9.0,
    'currency': 'EUR',
    'depends': ['stock'],
    'data': [
        'security/ir.access.csv',
        'data/doctor_check_data.xml',
        'data/doctor_check_area_data.xml',
        'data/doctor_fix_data.xml',
        'data/doctor_cron.xml',
        'views/doctor_check_views.xml',
        'views/doctor_finding_views.xml',
        'views/doctor_product_health_views.xml',
        'views/doctor_case_views.xml',
        'views/doctor_channel_views.xml',
        'wizards/route_explainer_views.xml',
        'views/stock_picking_views.xml',
        'views/res_config_settings_views.xml',
        'wizards/stock_truth_views.xml',
        'wizards/fix_location_views.xml',
        'report/doctor_report.xml',
        'views/doctor_menus.xml',
    ],
    'images': [
        'static/description/banner.gif',
        'static/description/main_screenshot.gif',
    ],
    'assets': {
        'web.assets_backend': [
            'prisma_inventory_doctor/static/src/dashboard/*',
        ],
    },
    'installable': True,
    'application': False,
}
