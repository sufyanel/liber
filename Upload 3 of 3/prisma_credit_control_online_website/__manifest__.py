{
    "name": "Credit Control Online Website",
    "version": "20.0.1.0.0",
    "category": "Accounting/Accounting",
    "summary": "Hide pay later options in the shop for customers over their credit, for Odoo Online",
    "author": "Prisma Consulting",
    "website": "https://www.prismaconsults.com",
    "support": "ceo@prismaconsults.com",
    "license": "OPL-1",
    "depends": ["prisma_credit_control_online", "website_sale"],
    "data": [
        "data/credit_website.xml",
        "views/website_templates.xml",
        "views/payment_provider_views.xml",
    ],
    "auto_install": True,
    "installable": True,
}
