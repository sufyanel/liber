{
    "name": "Stock Forecast Planner",
    "version": "20.0.1.0.0",
    "category": "Inventory/Inventory",
    "summary": "A clearer Forecasted report and Replenishment screen: stockout dates, days of stock, demand and order value",
    "description": """
Rebuilds the Forecasted report and the Replenishment screen of Odoo Inventory:
projected stock chart with min and max, stockout date, days of stock, demand
history, timeline of documents, stock per warehouse and a replenishment
summary with status, demand, vendor and order value.
""",
    "author": "Prisma Consulting",
    "website": "https://www.prismaconsults.com",
    "support": "ceo@prismaconsults.com",
    "maintainer": "Prisma Consulting",
    "license": "OPL-1",
    "price": 9.0,
    "currency": "EUR",
    "depends": ["stock"],
    "data": [
        "data/ir_cron.xml",
        "views/stock_orderpoint_views.xml",
        "views/res_config_settings_views.xml",
    ],
    "assets": {
        "web.assets_backend": [
            "prisma_stock_forecast/static/src/core/*",
            "prisma_stock_forecast/static/src/forecast/*",
            "prisma_stock_forecast/static/src/replenish/*",
        ],
    },
    "images": ["static/description/cover_screenshot.gif"],
    "installable": True,
    "application": False,
    "post_init_hook": "_post_init_hook",
}
