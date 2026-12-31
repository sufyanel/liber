{
    "name": "Credit Control Website",
    "version": "20.0.1.0.0",
    "category": "Accounting/Accounting",
    "summary": "Hide pay later options in the online shop for customers over their credit",
    "author": "Prisma Consulting",
    "website": "https://www.prismaconsults.com",
    "support": "ceo@prismaconsults.com",
    "license": "OPL-1",
    "depends": ["prisma_credit_control", "website_sale"],
    "data": [
        "views/payment_provider_views.xml",
        "views/res_config_settings_views.xml",
        "views/website_templates.xml",
    ],
    "auto_install": True,
    "installable": True,
}
