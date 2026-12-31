{
    "name": "Credit Control POS",
    "version": "20.0.1.0.0",
    "category": "Accounting/Accounting",
    "summary": "Check customer credit before a Point of Sale order goes on the customer account",
    "author": "Prisma Consulting",
    "website": "https://www.prismaconsults.com",
    "support": "ceo@prismaconsults.com",
    "license": "OPL-1",
    "depends": ["prisma_credit_control", "point_of_sale"],
    "data": ["views/res_config_settings_views.xml"],
    "assets": {
        "point_of_sale._assets_pos": [
            "prisma_credit_control_pos/static/src/**/*",
        ],
    },
    "auto_install": True,
    "installable": True,
}
