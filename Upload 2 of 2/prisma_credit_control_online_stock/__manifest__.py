{
    "name": "Credit Control Online Deliveries",
    "version": "20.0.1.0.0",
    "category": "Accounting/Accounting",
    "summary": "Stop deliveries to customers on credit hold, for Odoo Online",
    "author": "Prisma Consulting",
    "website": "https://www.prismaconsults.com",
    "support": "ceo@prismaconsults.com",
    "license": "OPL-1",
    "depends": ["prisma_credit_control_online", "sale_stock"],
    "data": ["data/credit_stock.xml", "views/stock_picking_views.xml"],
    "auto_install": True,
    "installable": True,
}
