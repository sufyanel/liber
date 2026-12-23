from odoo import _, api, fields, models
from odoo.exceptions import UserError


class ShopifyExportWizard(models.TransientModel):
    _name = 'shopify.export.wizard'
    _description = 'Send products to Shopify'

    store_id = fields.Many2one('shopify.store', required=True,
                               default=lambda s: s.env['shopify.store'].search([('state', '=', 'connected')], limit=1))
    product_tmpl_ids = fields.Many2many('product.template', string='Products')
    status = fields.Selection([('DRAFT', 'Draft (hidden from the store)'), ('ACTIVE', 'Active')],
                              default=lambda s: s._default_status(), required=True,
                              help='Status of products created in Shopify. Linked products keep theirs.')
    update_existing = fields.Boolean('Update price, SKU and barcode of linked products', default=True)

    def _default_status(self):
        store = self.env['shopify.store'].search([('state', '=', 'connected')], limit=1)
        return store.export_status or 'DRAFT'

    @api.onchange('store_id')
    def _onchange_store_status(self):
        if self.store_id:
            self.status = self.store_id.export_status

    @api.model
    def default_get(self, fields_list):
        res = super().default_get(fields_list)
        if self.env.context.get('active_model') == 'product.template' and 'product_tmpl_ids' in fields_list:
            res['product_tmpl_ids'] = [(6, 0, self.env.context.get('active_ids') or [])]
        return res

    def action_export(self):
        self.ensure_one()
        if not self.product_tmpl_ids:
            raise UserError(_('Choose at least one product.'))
        created, updated = self.env['shopify.product.export'].export_templates(
            self.store_id, self.product_tmpl_ids, self.status, self.update_existing)
        return {
            'type': 'ir.actions.client', 'tag': 'display_notification',
            'params': {'message': _('%(c)s products created and %(u)s updated in Shopify.', c=created, u=updated),
                       'type': 'success', 'next': {'type': 'ir.actions.act_window_close'}},
        }
