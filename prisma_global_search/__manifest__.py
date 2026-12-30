{
    'name': 'Global Search',
    'version': '20.0.1.0.0',
    'category': 'Productivity/Search',
    'summary': 'Find any record, see what needs doing, and act on it from one search.',
    'sequence': 25,
    'description': """
Global Search
=============
One search for every customer, order, invoice and product in Odoo, and for the
work that is waiting. Press Ctrl+K on any screen.

- Search by name, number, phone, email, amount, date, note or attachment name
- Start screen with approvals, overdue work, reconciliation and key figures
- Cards with the lines and the transaction flow of a document
- Questions such as "overdue invoices" and shortcuts such as "so+"
- Synonyms and Search Analysis: see what people search without finding, fix it in one click
- Results follow the access rights of the user
- Odoo 20 Community and Enterprise

Based on Enterprise Search for Odoo 17 by Bay Forward (LGPL-3).
    """,
    'author': 'Prisma Consulting',
    'website': 'https://prismaconsults.com',
    'license': 'LGPL-3',
    'price': 9.0,
    'currency': 'EUR',
    'support': 'info@prismaconsults.com',
    'images': ['static/description/banner.gif', 'static/description/main_screenshot.gif'],
    'depends': [
        'web',
    ],
    'data': [
        'security/ir.access.csv',
        'data/provider_sync_cron.xml',
        'views/ask_help_views.xml',
        'views/configurable_search_views.xml',
        'views/search_learning_views.xml',
        'views/res_config_settings_views.xml',
        'views/res_users_views.xml',
    ],
    'assets': {
        'web.assets_tests': [
            'prisma_global_search/static/tests/tours/**/*',
        ],
        'web.assets_backend': [
            'prisma_global_search/static/src/scss/search_command_items.scss',
            'prisma_global_search/static/src/xml/search_command_items.xml',
            'prisma_global_search/static/src/js/compat.js',
            'prisma_global_search/static/src/js/icons.js',
            'prisma_global_search/static/src/js/search_command_items.js',
            'prisma_global_search/static/src/js/search_bar.js',
            'prisma_global_search/static/src/xml/icon_field.xml',
            'prisma_global_search/static/src/js/icon_field.js',
            'prisma_global_search/static/src/js/ask_help.js',
        ],
    },
    'post_init_hook': 'post_init_hook',
    'uninstall_hook': 'uninstall_hook',
    'installable': True,
    'application': True,
    'auto_install': False,
}
