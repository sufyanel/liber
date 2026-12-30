{
    'name': 'Global Search: Enterprise Home Screen',
    'version': '20.0.1.0.0',
    'category': 'Hidden',
    'summary': 'Typing on the Enterprise home screen opens Global Search.',
    'author': 'Prisma Consulting',
    'website': 'https://prismaconsults.com',
    'license': 'LGPL-3',
    'depends': ['prisma_global_search', 'web_enterprise'],
    'assets': {
        'web.assets_backend': [
            'prisma_global_search_enterprise/static/src/js/home_menu.js',
        ],
    },
    'installable': True,
    'auto_install': True,
}
