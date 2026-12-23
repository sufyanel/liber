from odoo import _, fields, models
from odoo.exceptions import UserError


class ProductTemplate(models.Model):
    _inherit = 'product.template'

    shopify_binding_ids = fields.One2many('shopify.product.binding', 'product_tmpl_id')
    shopify_linked = fields.Boolean(compute='_compute_shopify_linked', search='_search_shopify_linked')
    shopify_no_stock = fields.Boolean('Do not send stock to Shopify',
                                      help='Shopify keeps its own quantity for this product.')

    def _compute_shopify_linked(self):
        for tmpl in self:
            tmpl.shopify_linked = bool(tmpl.shopify_binding_ids)

    def _search_shopify_linked(self, operator, value):
        if operator not in ('=', '!=') or not isinstance(value, bool):
            raise UserError(_('Unsupported search on Shopify link.'))
        linked = operator == '=' and value or operator == '!=' and not value
        return [('shopify_binding_ids', '!=' if linked else '=', False)]

    def action_shopify_sync_now(self):
        """Pull these products from Shopify now and report what changed."""
        bindings = self.shopify_binding_ids
        if not bindings:
            raise UserError(_('These products are not linked to a Shopify store.'))
        lines = []
        importer = self.env['shopify.product.import']
        for binding in bindings:
            changes = importer.sync_one(binding.store_id, binding.shopify_id)
            name = binding.product_tmpl_id.display_name
            if changes:
                lines.append(_('%(name)s (%(store)s): %(changes)s', name=name, store=binding.store_id.name,
                               changes='; '.join(changes)))
            else:
                lines.append(_('%(name)s (%(store)s): already up to date', name=name, store=binding.store_id.name))
        return {
            'type': 'ir.actions.client', 'tag': 'display_notification',
            'params': {'title': _('Synced from Shopify'), 'message': '\n'.join(lines),
                       'type': 'success', 'sticky': len(lines) > 1},
        }

    def action_shopify_export(self):
        return {
            'type': 'ir.actions.act_window', 'res_model': 'shopify.export.wizard', 'view_mode': 'form',
            'name': _('Send to Shopify'),
            'target': 'new', 'context': {'default_product_tmpl_ids': [(6, 0, self.ids)]},
        }


class ProductProduct(models.Model):
    _inherit = 'product.product'

    shopify_variant_ids = fields.One2many('shopify.variant.binding', 'product_id')

    def action_shopify_sync_now(self):
        return self.product_tmpl_id.action_shopify_sync_now()
