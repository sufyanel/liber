from odoo import fields, models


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
