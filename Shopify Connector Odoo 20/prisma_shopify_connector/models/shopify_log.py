from odoo import api, fields, models


class ShopifyApiLog(models.Model):
    """One row per call to Shopify, kept only when the setting is on. For finding slow or failing calls."""
    _name = 'shopify.api.log'
    _description = 'Shopify API Call'
    _order = 'id desc'

    store_id = fields.Many2one('shopify.store', required=True, ondelete='cascade', index=True)
    company_id = fields.Many2one(related='store_id.company_id', store=True)
    operation = fields.Char(index=True)
    duration_ms = fields.Integer('Time (ms)')
    budget_left = fields.Integer('Query budget left')
    error = fields.Text()
    failed = fields.Boolean(compute='_compute_failed', store=True)

    @api.depends('error')
    def _compute_failed(self):
        for rec in self:
            rec.failed = bool(rec.error)
