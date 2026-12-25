"""Hooks on Odoo documents: they queue the QuickBooks work and show where each record stands."""
from odoo import _, api, fields, models
from odoo.exceptions import UserError

QBO_STATES = [('none', 'Not sent'), ('queued', 'Queued'), ('sent', 'In QuickBooks'), ('mismatch', 'Totals differ'),
              ('error', 'Problem')]

PARTNER_FIELDS = {'name', 'email', 'phone', 'street', 'street2', 'city', 'zip', 'state_id', 'country_id', 'vat',
                  'website', 'is_company', 'parent_id', 'property_payment_term_id', 'property_supplier_payment_term_id',
                  'active', 'comment', 'qbo_tax_exemption', 'qbo_resale_number', 'qbo_gst_type'}
PRODUCT_FIELDS = {'name', 'default_code', 'list_price', 'lst_price', 'standard_price', 'description_sale',
                  'description_purchase', 'taxes_id', 'supplier_taxes_id', 'active', 'property_account_income_id',
                  'property_account_expense_id', 'categ_id'}


class QboLinkedMixin(models.AbstractModel):
    """Shared fields: where the record stands in QuickBooks."""
    _name = 'qbo.linked.mixin'
    _description = 'QuickBooks status'

    qbo_state = fields.Selection(QBO_STATES, 'QuickBooks status', default='none', copy=False, index=True,
                                 help='Whether the record is in QuickBooks: not sent, waiting, sent, or a problem.')
    qbo_error = fields.Text('QuickBooks problem', copy=False, help='What went wrong the last time the record was sent.')
    qbo_ref = fields.Char('QuickBooks reference', compute='_compute_qbo_ref',
                          help='Name or number of the record in QuickBooks.')
    qbo_pay_link = fields.Char('QuickBooks payment link', compute='_compute_qbo_ref',
                               help='Link where the customer can pay the invoice online through QuickBooks Payments.')

    def _qbo_bindings(self):
        return self.env['qbo.binding'].sudo().search([('res_model', '=', self._name), ('res_id', 'in', self.ids)])

    def _compute_qbo_ref(self):
        bindings = self._qbo_bindings() if self.ids else self.env['qbo.binding']
        by_id = {}
        for binding in bindings:
            by_id.setdefault(binding.res_id, binding)
        for rec in self:
            binding = by_id.get(rec.id)
            rec.qbo_ref = f'{binding.qbo_type.split(".")[0]} {binding.qbo_name or binding.qbo_id}' if binding else False
            rec.qbo_pay_link = binding.pay_link if binding else False

    def _qbo_connections(self, company=None):
        company = company or (self.company_id if 'company_id' in self._fields and self.company_id else self.env.company)
        return self.env['qbo.connection'].sudo().search([('company_id', '=', company.id), ('state', '=', 'connected'),
                                                         ('sync_active', '=', True)])

    def action_qbo_send(self):
        """Button: send (again) to QuickBooks now."""
        jobs = self.env['qbo.job']
        for rec in self:
            connections = rec._qbo_connections()
            if not connections:
                raise UserError(_('No connected QuickBooks company for %s.', rec.company_id.display_name
                                  if 'company_id' in rec._fields else self.env.company.display_name))
            for connection in connections:
                jobs |= self.env['qbo.export'].sudo().queue_record(connection, rec, forced=True, topic='button')
        jobs.with_context(qbo_force_out=True).run()
        failed = jobs.filtered(lambda j: j.state == 'attention')
        if failed:
            raise UserError('\n'.join(f'{j.display_label}: {j.message}' for j in failed))
        return {'type': 'ir.actions.client', 'tag': 'display_notification',
                'params': {'message': _('Sent to QuickBooks.'), 'type': 'success',
                           'next': {'type': 'ir.actions.act_window_close'}}}

    def _qbo_queue_order(self, kind, only_bound=False):
        if self.env.context.get('qbo_syncing'):
            return
        key = 'estimates' if kind == 'estimate' else 'purchase_orders'
        entity = 'Estimate' if kind == 'estimate' else 'PurchaseOrder'
        for order in self:
            for connection in order._qbo_connections():
                if not connection.direction_out(key):
                    continue
                if only_bound and not self.env['qbo.binding'].sudo().lookup(connection, order, entity):
                    continue
                self.env['qbo.job'].sudo().enqueue(connection, kind, order, topic='confirmed', delay=0)

    qbo_us_tax = fields.Boolean('QuickBooks works out the sales tax', compute='_compute_qbo_us_tax',
                                help='US automated sales tax: QuickBooks works out the tax from the addresses, so '
                                     'Odoo\'s tax amount is not kept.')

    def _compute_qbo_us_tax(self):
        for rec in self:
            rec.qbo_us_tax = any(c.effective_tax_mode() == 'ast' for c in rec._qbo_connections())

    def action_qbo_tax_from_qbo(self):
        """Button: put the US sales tax QuickBooks works out on this document."""
        amounts = []
        for rec in self:
            connection = rec._qbo_connections().filtered(lambda c: c.effective_tax_mode() == 'ast')[:1]
            if not connection:
                raise UserError(_('No connected QuickBooks company works out US sales tax for %s.',
                                  rec.company_id.display_name))
            amounts.append(self.env['qbo.export'].sudo().with_company(rec.company_id).tax_from_qbo(
                connection, rec.sudo()))
        return {'type': 'ir.actions.client', 'tag': 'display_notification',
                'params': {'message': _('Sales tax from QuickBooks: %s', ', '.join(f'{a:.2f}' for a in amounts)),
                           'type': 'success', 'next': {'type': 'ir.actions.client', 'tag': 'soft_reload'}}}

    def action_qbo_open_links(self):
        return {'type': 'ir.actions.act_window', 'res_model': 'qbo.binding', 'name': _('QuickBooks links'),
                'domain': [('res_model', '=', self._name), ('res_id', 'in', self.ids)], 'view_mode': 'list,form'}

    def action_qbo_open_jobs(self):
        return {'type': 'ir.actions.act_window', 'res_model': 'qbo.job', 'name': _('QuickBooks jobs'),
                'domain': [('res_model', '=', self._name), ('res_id', 'in', self.ids)], 'view_mode': 'list,form'}


class AccountMove(models.Model):
    _name = 'account.move'
    _inherit = ['account.move', 'qbo.linked.mixin']

    def _post(self, soft=True):
        posted = super()._post(soft=soft)
        if not self.env.context.get('qbo_syncing'):
            posted._qbo_queue_auto()
        return posted

    def _qbo_queue_auto(self):
        Export = self.env['qbo.export'].sudo()
        queued = self.env['qbo.job']
        for move in self:
            for connection in move._qbo_connections():
                if connection.export_trigger != 'auto':
                    continue
                if Export.should_send_move(connection, move) or (connection.entry_mode == 'entry' and
                                                                 Export.should_send_entry(connection, move)):
                    queued |= Export.queue_record(connection, move, topic='posted')
        if queued:
            self.filtered(lambda m: m.qbo_state in ('none', False)).with_context(qbo_syncing=True).write(
                {'qbo_state': 'queued'})
            queued._trigger_worker()

    def button_cancel(self):
        bound = self._qbo_bindings().filtered(lambda b: b.origin == 'odoo' and not b.voided)
        res = super().button_cancel()
        if not self.env.context.get('qbo_syncing'):
            for binding in bound:
                self.env['qbo.job'].sudo().enqueue(binding.connection_id, 'cancel', self.browse(binding.res_id),
                                                   payload={'entity': binding.qbo_type}, topic='cancelled')
        return res

    def action_qbo_send_pay_link(self):
        """Button: email the invoice with the QuickBooks pay now link, from Odoo."""
        self.ensure_one()
        if not self.qbo_pay_link:
            raise UserError(_('%s has no QuickBooks payment link yet. Turn on QuickBooks Payments and "Keep the '
                              'QuickBooks payment link", give the customer an email, and send the invoice again.',
                              self.display_name))
        template = self.env.ref('prisma_quickbooks_connector.mail_template_pay_link')
        return {'type': 'ir.actions.act_window', 'res_model': 'mail.compose.message', 'view_mode': 'form',
                'target': 'new', 'name': _('Send the QuickBooks payment link'),
                'context': {'default_model': 'account.move', 'default_res_ids': self.ids,
                            'default_template_id': template.id, 'default_composition_mode': 'comment',
                            'force_email': True}}


class AccountPayment(models.Model):
    _name = 'account.payment'
    _inherit = ['account.payment', 'qbo.linked.mixin']

    def action_post(self):
        res = super().action_post()
        if not self.env.context.get('qbo_syncing'):
            self._qbo_queue_auto()
        return res

    def _qbo_queue_auto(self):
        Export = self.env['qbo.export'].sudo()
        queued = self.env['qbo.job']
        for payment in self:
            for connection in payment._qbo_connections():
                if connection.export_trigger == 'auto' and Export.should_send_payment(connection, payment):
                    queued |= Export.queue_record(connection, payment, topic='posted')
        if queued:
            queued._trigger_worker()

    def write(self, vals):
        res = super().write(vals)
        if 'invoice_ids' in vals and not self.env.context.get('qbo_syncing'):
            # Payments without a journal entry (Odoo Accounting with no outstanding account on the journal) are
            # matched by linking invoices: send the new split of the payment.
            self.filtered(lambda p: not p.move_id and p.state in ('paid', 'reconciled', 'in_process'))._qbo_queue_auto()
        return res

    def action_cancel(self):
        bound = self._qbo_bindings().filtered(lambda b: b.origin == 'odoo' and not b.voided)
        res = super().action_cancel()
        if not self.env.context.get('qbo_syncing'):
            for binding in bound:
                self.env['qbo.job'].sudo().enqueue(binding.connection_id, 'cancel', self.browse(binding.res_id),
                                                   payload={'entity': binding.qbo_type}, topic='cancelled')
        return res


class AccountPartialReconcile(models.Model):
    _inherit = 'account.partial.reconcile'

    @api.model_create_multi
    def create(self, vals_list):
        partials = super().create(vals_list)
        if not self.env.context.get('qbo_syncing'):
            partials._qbo_queue_credits()
        return partials

    def _qbo_queue_credits(self):
        invoice_types = {'out_invoice', 'in_invoice'}
        refund_types = {'out_refund', 'in_refund'}
        for partial in self:
            moves = partial.debit_move_id.move_id | partial.credit_move_id.move_id
            types = set(moves.mapped('move_type'))
            if not (types & invoice_types and types & refund_types) or len(moves) != 2:
                continue
            for connection in self.env['qbo.connection'].sudo().search([
                    ('company_id', '=', partial.company_id.id), ('state', '=', 'connected'),
                    ('sync_active', '=', True), ('apply_credits', '=', True)]):
                key = 'invoices' if 'out_invoice' in types else 'bills'
                if connection.direction_out(key):
                    self.env['qbo.job'].sudo().enqueue(connection, 'credit_apply', partial, topic='matched',
                                                       delay=1)


class ResPartner(models.Model):
    _name = 'res.partner'
    _inherit = ['res.partner', 'qbo.linked.mixin']

    def write(self, vals):
        res = super().write(vals)
        if not self.env.context.get('qbo_syncing') and PARTNER_FIELDS & set(vals):
            self._qbo_queue_update()
        return res

    def _qbo_queue_update(self):
        bindings = self.env['qbo.binding'].sudo().search([('res_model', '=', 'res.partner'),
                                                          ('res_id', 'in', self.commercial_partner_id.ids),
                                                          '|', ('qbo_type', '=like', 'Customer%'),
                                                          ('qbo_type', '=like', 'Vendor%')])
        for binding in bindings:
            connection = binding.connection_id
            side = binding.qbo_type.split('.')[0]
            key = 'customers' if side == 'Customer' else 'vendors'
            if connection.state != 'connected' or not connection.sync_active or not connection.direction_out(key):
                continue
            currency = binding.qbo_type.split('.')[1] if '.' in binding.qbo_type else None
            self.env['qbo.job'].sudo().enqueue(connection, 'customer' if side == 'Customer' else 'vendor',
                                               self.browse(binding.res_id), payload={'currency': currency},
                                               topic='changed', delay=1)


class ProductProduct(models.Model):
    _name = 'product.product'
    _inherit = ['product.product', 'qbo.linked.mixin']

    def write(self, vals):
        res = super().write(vals)
        if not self.env.context.get('qbo_syncing') and PRODUCT_FIELDS & set(vals):
            self._qbo_queue_update()
        return res

    def _qbo_queue_update(self):
        bindings = self.env['qbo.binding'].sudo().search([('res_model', '=', 'product.product'),
                                                          ('res_id', 'in', self.ids), ('qbo_type', '=', 'Item')])
        for binding in bindings:
            connection = binding.connection_id
            if connection.state == 'connected' and connection.sync_active and connection.direction_out('products') \
                    and connection.item_mode == 'product':
                self.env['qbo.job'].sudo().enqueue(connection, 'item', self.browse(binding.res_id), topic='changed',
                                                   delay=1)


class ProductTemplate(models.Model):
    _inherit = 'product.template'

    def write(self, vals):
        res = super().write(vals)
        if not self.env.context.get('qbo_syncing') and PRODUCT_FIELDS & set(vals):
            self.product_variant_ids._qbo_queue_update()
        return res


class SaleOrder(models.Model):
    _name = 'sale.order'
    _inherit = ['sale.order', 'qbo.linked.mixin']

    def action_confirm(self):
        res = super().action_confirm()
        self._qbo_queue_order('estimate')
        return res

    def action_quotation_sent(self):
        res = super().action_quotation_sent()
        self._qbo_queue_order('estimate')
        return res

    def _action_cancel(self):
        res = super()._action_cancel()
        self._qbo_queue_order('estimate', only_bound=True)
        return res


class PurchaseOrder(models.Model):
    _name = 'purchase.order'
    _inherit = ['purchase.order', 'qbo.linked.mixin']

    def button_confirm(self):
        res = super().button_confirm()
        self._qbo_queue_order('purchase_order')
        return res

    def button_cancel(self):
        res = super().button_cancel()
        self._qbo_queue_order('purchase_order', only_bound=True)
        return res


class StockMove(models.Model):
    _inherit = 'stock.move'

    def _action_done(self, cancel_backorder=False):
        moves = super()._action_done(cancel_backorder=cancel_backorder)
        if self.env.context.get('qbo_syncing'):
            return moves
        adjustments = moves.filtered(lambda m: m.state == 'done' and (
            {m.location_id.usage, m.location_dest_id.usage} & {'inventory'}) and
            'internal' in {m.location_id.usage, m.location_dest_id.usage})
        for move in adjustments:
            for connection in self.env['qbo.connection'].sudo().search([
                    ('company_id', '=', move.company_id.id), ('state', '=', 'connected'), ('sync_active', '=', True),
                    ('dir_stock', '=', 'to_qbo')]):
                internal = move.location_dest_id if move.location_dest_id.usage == 'internal' else move.location_id
                if connection.stock_location_ids and internal not in connection.stock_location_ids:
                    continue
                if self.env['qbo.binding'].sudo().lookup(connection, move.product_id, 'Item'):
                    self.env['qbo.job'].sudo().enqueue(connection, 'stock', move, topic='stock')
        return moves
