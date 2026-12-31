from odoo import fields, models

RANGES = [("30", "30 days"), ("90", "90 days"), ("180", "180 days"), ("365", "365 days")]


class ResCompany(models.Model):
    _inherit = "res.company"

    prisma_forecast_new_screen = fields.Boolean(string="Open the New Forecast Screen", default=True)
    prisma_forecast_range = fields.Selection(RANGES, string="Default Range", default="90",
                                             required=True)
    prisma_forecast_history_days = fields.Integer(string="Demand History (Days)", default=90)
    prisma_forecast_soon_days = fields.Integer(string="Running Out Soon (Days)", default=7)
    prisma_forecast_overstock_days = fields.Integer(string="Overstock After (Days)", default=120)
    prisma_forecast_include_draft = fields.Boolean(string="Count Quotations and RFQs",
                                                   default=True)
    prisma_forecast_show_value = fields.Boolean(string="Show Values", default=True)
    prisma_forecast_refresh_on_open = fields.Boolean(string="Refresh When Opened", default=True)
