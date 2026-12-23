from odoo import _, fields, models


class SaleOrder(models.Model):
    _inherit = 'sale.order'

    shopify_store_id = fields.Many2one('shopify.store', 'Shopify store', copy=False, index=True, readonly=True)
    shopify_order_id = fields.Char('Shopify order ID', copy=False, readonly=True, index='btree_not_null')
    shopify_order_name = fields.Char('Shopify order', copy=False, readonly=True)
    shopify_financial_status = fields.Char('Payment status', copy=False, readonly=True)
    shopify_fulfillment_status = fields.Char('Fulfilment status', copy=False, readonly=True)
    shopify_gateway = fields.Char('Payment gateway', copy=False, readonly=True)
    shopify_updated_at = fields.Datetime('Updated in Shopify', copy=False, readonly=True)
    shopify_cancelled = fields.Boolean('Cancelled in Shopify', copy=False, readonly=True)
    shopify_risk = fields.Selection([('NONE', 'No assessment'), ('ACCEPT', 'Low risk'), ('INVESTIGATE', 'Investigate'),
                                     ('CANCEL', 'High risk')], 'Fraud risk', copy=False, readonly=True)
    shopify_hold_reason = fields.Char('Held because', copy=False, readonly=True)
    shopify_workflow_id = fields.Many2one('shopify.workflow', 'Shopify workflow', copy=False, readonly=True)
    shopify_rule_id = fields.Many2one('shopify.order.rule', 'Order rule used', copy=False, readonly=True)

    _shopify_order_unique = models.Constraint(
        'unique(shopify_store_id, shopify_order_id)', 'This Shopify order was already imported.')

    def action_cancel(self):
        res = super().action_cancel()
        if not self.env.context.get('shopify_from_shopify'):
            cancelled = self.filtered(lambda o: o.state == 'cancel' and o.shopify_store_id.cancel_in_shopify
                                      and not o.shopify_cancelled)
            if cancelled:
                self.env['shopify.order.import'].sudo().queue_cancel(cancelled.sudo())
        return res

    def action_shopify_run_workflow(self):
        """Run the remaining workflow steps, for example after checking a held order."""
        importer = self.env['shopify.order.import'].sudo()
        for order in self.filtered('shopify_store_id'):
            order.sudo().shopify_hold_reason = False
            notes = importer.with_company(order.company_id).run_workflow(order.shopify_store_id, order.sudo())
            order.message_post(body=_('Shopify workflow: %s', ', '.join(notes) or _('nothing left to do')))
        return True

    def action_open_in_shopify(self):
        self.ensure_one()
        number = (self.shopify_order_id or '').rsplit('/', 1)[-1]
        return {'type': 'ir.actions.act_url', 'target': 'new',
                'url': f'https://{self.shopify_store_id.domain}/admin/orders/{number}'}


class SaleOrderLine(models.Model):
    _inherit = 'sale.order.line'

    shopify_line_id = fields.Char('Shopify line ID', copy=False, readonly=True, index='btree_not_null')
