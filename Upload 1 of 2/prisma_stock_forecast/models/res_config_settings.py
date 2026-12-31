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
