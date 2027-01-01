{
    "name": "Credit Control Online POS",
    "version": "20.0.1.0.0",
    "category": "Accounting/Accounting",
    "summary": "Check customer credit before a POS order goes on the customer account, for Odoo Online",
    "author": "Prisma Consulting",
    "website": "https://www.prismaconsults.com",
    "support": "ceo@prismaconsults.com",
    "license": "OPL-1",
    "depends": ["prisma_credit_control_online", "point_of_sale"],
    "assets": {
        "point_of_sale._assets_pos": [
            "prisma_credit_control_online_pos/static/src/app/credit_check.js",
        ],
    },
    "auto_install": True,
    "installable": True,
}
