from datetime import timedelta

from odoo import _, api, fields, models
from odoo.exceptions import UserError

from ..lib.client import make_gid


class ShopifyImportWizard(models.TransientModel):
    """Import exactly what you want: everything, a date range, or chosen Shopify ids."""
    _name = 'shopify.import.wizard'
    _description = 'Import from Shopify'

    store_id = fields.Many2one('shopify.store', required=True)
    what = fields.Selection([('order', 'Orders'), ('product', 'Products'), ('customer', 'Customers'),
                             ('payout', 'Payouts')], default='order', required=True)
    mode = fields.Selection([('since', 'Changed since the last check'), ('range', 'Updated between two dates'),
                             ('ids', 'These Shopify numbers'), ('all', 'Everything')], default='since', required=True)
    date_from = fields.Datetime(default=lambda s: fields.Datetime.now() - timedelta(days=7))
    date_to = fields.Datetime(default=fields.Datetime.now)
    shopify_ids = fields.Text('Shopify numbers', help='One per line or separated by commas, as shown in the Shopify '
                                                      'admin address, for example 5612345678901.')
    process_now = fields.Boolean('Process the queue right away', default=True)

    def _query(self):
        if self.mode == 'range':
            if not (self.date_from and self.date_to) or self.date_from > self.date_to:
                raise UserError(_('Give a start date before the end date.'))
            fmt = '%Y-%m-%dT%H:%M:%SZ'
            return f"updated_at:>='{self.date_from.strftime(fmt)}' updated_at:<='{self.date_to.strftime(fmt)}'"
        return None

    def action_import(self):
        self.ensure_one()
        store = self.store_id._worker()
        env = store.env
        Job = env['shopify.job']
        count = 0
        kind_gid = {'order': 'Order', 'product': 'Product', 'customer': 'Customer'}
        if self.mode == 'ids':
            if self.what == 'payout':
                raise UserError(_('Payouts are imported by date only.'))
            ids = [i.strip() for i in (self.shopify_ids or '').replace(',', '\n').split('\n') if i.strip()]
            if not ids:
                raise UserError(_('Enter at least one Shopify number.'))
            for value in ids:
                Job.enqueue(store, self.what, make_gid(kind_gid[self.what], value), payload='', priority=5)
                count += 1
        elif self.what == 'order':
            if self.mode == 'all':
                count = env['shopify.order.import'].queue_orders(store, since=store.import_orders_from or
                                                                  fields.Datetime.now() - timedelta(days=3650))
            elif self.mode == 'range':
                count = self._queue_orders_range(store)
            else:
                count = env['shopify.order.import'].queue_orders(store)
        elif self.what == 'product':
            if self.mode == 'all':
                count = env['shopify.product.import'].queue_products(store, since=fields.Datetime.to_datetime('2000-01-01'))
            elif self.mode == 'range':
                count = env['shopify.product.import'].queue_products(store, since=self.date_from)
            else:
                count = env['shopify.product.import'].queue_products(store)
        elif self.what == 'customer':
            query = {'range': self._query(), 'all': ''}.get(self.mode)
            count = env['shopify.customer.sync'].queue_customers(store, query=query)
        else:
            since = self.date_from if self.mode == 'range' else (fields.Datetime.to_datetime('2000-01-01')
                                                                 if self.mode == 'all' else None)
            count = env['shopify.payout.import'].queue_payouts(store, since=since)
        if self.process_now:
            Job.search([('store_id', '=', store.id), ('kind', '=', self.what), ('state', '=', 'pending')]).run()
        return {
            'type': 'ir.actions.client', 'tag': 'display_notification',
            'params': {'message': _('%s records queued.', count), 'type': 'success',
                       'next': {'type': 'ir.actions.act_window_close'}},
        }

    def _queue_orders_range(self, store):
        from ..lib import queries as Q
        Job = store.env['shopify.job']
        count = 0
        for node in store._client().paginate(Q.ORDERS, {'query': self._query() + ' status:any'}, ['orders']):
            Job.enqueue(store, 'order', node['id'], payload=node, reference=node.get('name'))
            count += 1
        return count


class ShopifyCustomerExportWizard(models.TransientModel):
    _name = 'shopify.customer.export.wizard'
    _description = 'Send contacts to Shopify'

    store_id = fields.Many2one('shopify.store', required=True,
                               default=lambda s: s.env['shopify.store'].search([('state', '=', 'connected')], limit=1))
    partner_ids = fields.Many2many('res.partner', string='Contacts')

    @api.model
    def default_get(self, fields_list):
        res = super().default_get(fields_list)
        if self.env.context.get('active_model') == 'res.partner' and 'partner_ids' in fields_list:
            res['partner_ids'] = [(6, 0, self.env.context.get('active_ids') or [])]
        return res

    def action_export(self):
        self.ensure_one()
        if not self.partner_ids:
            raise UserError(_('Choose at least one contact.'))
        store = self.store_id._worker()
        created, updated = store.env['shopify.customer.sync'].export_partners(store, self.partner_ids.sudo())
        return {
            'type': 'ir.actions.client', 'tag': 'display_notification',
            'params': {'message': _('%(c)s customers created and %(u)s updated in Shopify.', c=created, u=updated),
                       'type': 'success', 'next': {'type': 'ir.actions.act_window_close'}},
        }


class ShopifyReportWizard(models.TransientModel):
    _name = 'shopify.report.wizard'
    _description = 'Shopify sales summary'

    store_ids = fields.Many2many('shopify.store', string='Stores',
                                 default=lambda s: s.env['shopify.store'].search([]))
    date_from = fields.Date(required=True, default=lambda s: fields.Date.today().replace(day=1))
    date_to = fields.Date(required=True, default=fields.Date.today)

    def _report_data(self):
        self.ensure_one()
        if self.date_from > self.date_to:
            raise UserError(_('The start date must be before the end date.'))
        return {'store_ids': self.store_ids.ids or self.env['shopify.store'].search([]).ids,
                'date_from': fields.Date.to_string(self.date_from), 'date_to': fields.Date.to_string(self.date_to)}

    def action_print(self):
        data = self._report_data()
        return self.env.ref('prisma_shopify_connector.action_report_sales_summary').report_action(self, data=data)
