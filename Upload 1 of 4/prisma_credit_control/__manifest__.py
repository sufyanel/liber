{
    "name": "Credit Control",
    "version": "20.0.1.0.5",
    "category": "Accounting/Accounting",
    "summary": "Customer credit limits, overdue rules, holds, approvals and a credit dashboard",
    "description": """
Credit limits per customer with policies, overdue rules, credit holds,
approval levels, temporary limits, credit reviews, a dashboard and reports.
Checks quotations, invoices, deliveries, Point of Sale and the website.
""",
    "author": "Prisma Consulting",
    "website": "https://www.prismaconsults.com",
    "support": "ceo@prismaconsults.com",
    "maintainer": "Prisma Consulting",
    "license": "OPL-1",
    "price": 9.0,
    "currency": "EUR",
    "depends": ["sale", "account", "mail"],
    "data": [
        "security/credit_security.xml",
        "security/ir.access.csv",
        "data/credit_data.xml",
        "report/credit_statement.xml",
        "views/credit_views.xml",
    ],
    "demo": ["data/credit_demo.xml"],
    "assets": {
        "web.assets_backend": [
            "prisma_credit_control/static/src/dashboard/credit_edition.js",
            "prisma_credit_control/static/src/dashboard/credit_dashboard.js",
            "prisma_credit_control/static/src/dashboard/credit_dashboard.xml",
            "prisma_credit_control/static/src/dashboard/credit_dashboard.scss",
        ],
    },
    "images": ["static/description/cover_screenshot.gif"],
    "installable": True,
    "application": True,
    "post_init_hook": "_post_init_hook",
    "uninstall_hook": "_uninstall_hook",
}
