from odoo import api, fields, models


class ResCompany(models.Model):
    _inherit = "res.company"

    prisma_credit_pos_offline = fields.Selection(
        [("allow", "Allow the sale"), ("block", "Refuse the sale")],
        string="When the Till Is Offline", default="allow", required=True)
    prisma_credit_pos_manager_override = fields.Boolean(
        string="POS Managers Can Override", default=True)

    @api.model
    def _load_pos_data_fields(self, config):
        return super()._load_pos_data_fields(config) + ["prisma_credit_pos_offline"]


class ResConfigSettings(models.TransientModel):
    _inherit = "res.config.settings"

    prisma_credit_pos_offline = fields.Selection(
        related="company_id.prisma_credit_pos_offline", readonly=False)
    prisma_credit_pos_manager_override = fields.Boolean(
        related="company_id.prisma_credit_pos_manager_override", readonly=False)
