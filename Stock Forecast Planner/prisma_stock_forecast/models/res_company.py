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
    # planning settings used by the dashboard
    prisma_forecast_service_level = fields.Float(
        string="Service Level (%)", default=95.0,
        help="Share of replenishment cycles that should not run out. Sets the safety stock.")
    prisma_forecast_default_lead = fields.Integer(
        string="Default Lead Time (Days)", default=7,
        help="Used when a product has no reordering rule and no vendor delay.")
    prisma_forecast_order_cost = fields.Float(
        string="Cost per Order", default=50.0,
        help="Cost of placing one purchase order, used for the economic order quantity.")
    prisma_forecast_holding_rate = fields.Float(
        string="Holding Cost per Year (%)", default=25.0,
        help="Yearly cost of keeping stock, as a share of its value.")
    prisma_forecast_dead_days = fields.Integer(
        string="Dead Stock After (Days)", default=90,
        help="Products in stock that have not been delivered for this many days.")
    prisma_forecast_abc_a = fields.Float(
        string="Class A up to (%)", default=80.0,
        help="Products making up this share of consumption value are class A.")
    prisma_forecast_abc_b = fields.Float(
        string="Class B up to (%)", default=95.0,
        help="Products up to this cumulative share are class B, the rest class C.")
    prisma_forecast_xyz_x = fields.Float(
        string="Class X up to (CV)", default=0.5,
        help="Weekly demand variation (coefficient of variation) up to this is class X.")
    prisma_forecast_xyz_y = fields.Float(
        string="Class Y up to (CV)", default=1.0,
        help="Up to this is class Y, above it class Z.")


class ResConfigSettings(models.TransientModel):
    _inherit = "res.config.settings"

    prisma_forecast_new_screen = fields.Boolean(
        related="company_id.prisma_forecast_new_screen", readonly=False)
    prisma_forecast_range = fields.Selection(
        related="company_id.prisma_forecast_range", readonly=False)
    prisma_forecast_history_days = fields.Integer(
        related="company_id.prisma_forecast_history_days", readonly=False)
    prisma_forecast_soon_days = fields.Integer(
        related="company_id.prisma_forecast_soon_days", readonly=False)
    prisma_forecast_overstock_days = fields.Integer(
        related="company_id.prisma_forecast_overstock_days", readonly=False)
    prisma_forecast_include_draft = fields.Boolean(
        related="company_id.prisma_forecast_include_draft", readonly=False)
    prisma_forecast_show_value = fields.Boolean(
        related="company_id.prisma_forecast_show_value", readonly=False)
    prisma_forecast_refresh_on_open = fields.Boolean(
        related="company_id.prisma_forecast_refresh_on_open", readonly=False)
    prisma_forecast_service_level = fields.Float(
        related="company_id.prisma_forecast_service_level", readonly=False)
    prisma_forecast_default_lead = fields.Integer(
        related="company_id.prisma_forecast_default_lead", readonly=False)
    prisma_forecast_order_cost = fields.Float(
        related="company_id.prisma_forecast_order_cost", readonly=False)
    prisma_forecast_holding_rate = fields.Float(
        related="company_id.prisma_forecast_holding_rate", readonly=False)
    prisma_forecast_dead_days = fields.Integer(
        related="company_id.prisma_forecast_dead_days", readonly=False)
    prisma_forecast_abc_a = fields.Float(
        related="company_id.prisma_forecast_abc_a", readonly=False)
    prisma_forecast_abc_b = fields.Float(
        related="company_id.prisma_forecast_abc_b", readonly=False)
    prisma_forecast_xyz_x = fields.Float(
        related="company_id.prisma_forecast_xyz_x", readonly=False)
    prisma_forecast_xyz_y = fields.Float(
        related="company_id.prisma_forecast_xyz_y", readonly=False)
