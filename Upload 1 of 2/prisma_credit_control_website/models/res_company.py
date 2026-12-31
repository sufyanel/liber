from odoo import fields, models


class ResCompany(models.Model):
    _inherit = "res.company"

    prisma_credit_website_message = fields.Text(
        string="Shop Message", translate=True,
        default="Paying later is not available for this order. Please pay online or contact us.")


class ResConfigSettings(models.TransientModel):
    _inherit = "res.config.settings"

    prisma_credit_website_message = fields.Text(
        related="company_id.prisma_credit_website_message", readonly=False)
