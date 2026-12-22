from odoo import _, fields, models


class ResPartner(models.Model):
    _inherit = 'res.partner'

    shopify_binding_ids = fields.One2many('shopify.customer.binding', 'partner_id')
    shopify_linked = fields.Boolean(compute='_compute_shopify_linked')

    def _compute_shopify_linked(self):
        for partner in self:
            partner.shopify_linked = bool(partner.shopify_binding_ids)

    def action_shopify_export(self):
        return {
            'type': 'ir.actions.act_window', 'res_model': 'shopify.customer.export.wizard', 'view_mode': 'form',
            'name': _('Send to Shopify'),
            'target': 'new', 'context': {'default_partner_ids': [(6, 0, self.ids)]},
        }
