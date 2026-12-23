import logging
from datetime import timedelta

from odoo import _, api, fields, models

from ..lib import queries as Q

_logger = logging.getLogger(__name__)


def _money(m):
    try:
        return float((m or {}).get('amount') or 0.0)
    except (TypeError, ValueError):
        return 0.0


class ShopifyPayout(models.Model):
    _name = 'shopify.payout'
    _description = 'Shopify Payments Payout'
    _order = 'date desc, id desc'

    name = fields.Char(compute='_compute_name', store=True)
    store_id = fields.Many2one('shopify.store', required=True, ondelete='cascade', index=True)
    company_id = fields.Many2one(related='store_id.company_id', store=True)
    shopify_id = fields.Char('Shopify payout ID', required=True, index=True)
    date = fields.Date(required=True)
    status = fields.Selection([('SCHEDULED', 'Scheduled'), ('IN_TRANSIT', 'In transit'), ('PAID', 'Paid'),
                               ('FAILED', 'Failed'), ('CANCELED', 'Cancelled')], index=True)
    currency_id = fields.Many2one('res.currency', required=True)
    amount = fields.Monetary('Net paid out', currency_field='currency_id')
    gross = fields.Monetary('Sales and refunds', currency_field='currency_id')
    fees = fields.Monetary(currency_field='currency_id')
    adjustments = fields.Monetary(currency_field='currency_id')
    line_ids = fields.One2many('shopify.payout.line', 'payout_id')
    line_count = fields.Integer(compute='_compute_line_count')
    statement_line_id = fields.Many2one('account.bank.statement.line', 'Bank statement line', readonly=True, copy=False)

    _store_payout_unique = models.Constraint('unique(store_id, shopify_id)', 'Payout already imported.')

    @api.depends('date', 'store_id')
    def _compute_name(self):
        for rec in self:
            rec.name = f'{rec.store_id.name or ""} {rec.date or ""}'.strip()

    def _compute_line_count(self):
        for rec in self:
            rec.line_count = len(rec.line_ids)

    def action_create_statement_line(self):
        for payout in self:
            payout._make_statement_line()
        return True

    def _make_statement_line(self):
        """A bank statement line for a paid payout, ready to reconcile with the bank."""
        self.ensure_one()
        journal = self.store_id.payout_journal_id
        if not journal or self.statement_line_id or self.status != 'PAID':
            return False
        journal_currency = journal.currency_id or journal.company_id.currency_id
        if journal_currency != self.currency_id:
            _logger.info('Shopify payout %s in %s not put in journal %s (%s)', self.shopify_id,
                         self.currency_id.name, journal.name, journal_currency.name)
            return False
        StatementLine = self.env['account.bank.statement.line']
        ref = _('Shopify payout %(store)s %(date)s', store=self.store_id.name, date=self.date)
        fees = self.currency_id.round(self.gross - self.amount) if self.store_id.payout_line_mode == 'gross' else 0
        if fees and not self.currency_id.is_zero(fees):
            # sales on one line, fees and adjustments on another, so fees can go to an expense account
            line = StatementLine.create({'journal_id': journal.id, 'date': self.date, 'amount': self.gross,
                                         'payment_ref': ref})
            StatementLine.create({'journal_id': journal.id, 'date': self.date, 'amount': -fees,
                                  'payment_ref': _('%s, fees and adjustments', ref)})
        else:
            line = StatementLine.create({'journal_id': journal.id, 'date': self.date, 'amount': self.amount,
                                         'payment_ref': ref})
        self.statement_line_id = line
        return line


class ShopifyPayoutLine(models.Model):
    _name = 'shopify.payout.line'
    _description = 'Shopify Payout Transaction'
    _order = 'payout_id, id'

    payout_id = fields.Many2one('shopify.payout', required=True, ondelete='cascade', index=True)
    company_id = fields.Many2one(related='payout_id.company_id', store=True)
    currency_id = fields.Many2one(related='payout_id.currency_id')
    shopify_id = fields.Char(index=True)
    kind = fields.Char('Type')
    amount = fields.Monetary(currency_field='currency_id')
    fee = fields.Monetary(currency_field='currency_id')
    net = fields.Monetary(currency_field='currency_id')
    order_ref = fields.Char('Shopify order')
    sale_order_id = fields.Many2one('sale.order', index=True)


class ShopifyPayoutImport(models.AbstractModel):
    _name = 'shopify.payout.import'
    _description = 'Shopify payout import'

    @api.model
    def queue_payouts(self, store, since=None):
        store.ensure_one()
        since = since or store.last_payout_sync or (fields.Datetime.now() - timedelta(days=30))
        query = f"issued_at:>='{since.strftime('%Y-%m-%d')}'"
        count = 0
        for node in store._client().paginate(Q.PAYOUTS, {'query': query}, ['shopifyPaymentsAccount', 'payouts']):
            self.env['shopify.job'].enqueue(store, 'payout', node['id'], payload=node,
                                            reference=_('Payout %s', (node.get('issuedAt') or '')[:10]))
            count += 1
        store.last_payout_sync = fields.Datetime.now()
        return count

    @api.model
    def _process_job(self, job):
        store = job.store_id
        node = job.payload_data()
        if not node:
            return _('Nothing to import.')
        payout = self.import_payout(store, node)
        job.link_record(payout)
        return _('Payout of %(amount).2f %(cur)s, %(n)s transactions', amount=payout.amount,
                 cur=payout.currency_id.name, n=payout.line_count)

    @api.model
    def import_payout(self, store, node):
        Payout = self.env['shopify.payout']
        net = node.get('net') or {}
        currency = self.env['res.currency'].with_context(active_test=False).search(
            [('name', '=', net.get('currencyCode') or store.shop_currency or 'USD')], limit=1) or store.company_id.currency_id
        summary = node.get('summary') or {}
        vals = {
            'store_id': store.id,
            'shopify_id': node['id'],
            'date': (node.get('issuedAt') or '')[:10] or fields.Date.today(),
            'status': node.get('status'),
            'currency_id': currency.id,
            'amount': _money(net),
            'gross': _money(summary.get('chargesGross')) + _money(summary.get('refundsFeeGross')),
            'fees': _money(summary.get('chargesFee')) + _money(summary.get('refundsFee'))
            + _money(summary.get('adjustmentsFee')),
            'adjustments': _money(summary.get('adjustmentsGross')),
        }
        payout = Payout.search([('store_id', '=', store.id), ('shopify_id', '=', node['id'])], limit=1)
        if payout:
            payout.write(vals)
        else:
            payout = Payout.create(vals)
        self._import_lines(store, payout)
        if store.payout_journal_id:
            payout._make_statement_line()
        return payout

    def _import_lines(self, store, payout):
        client = store._client()
        query = f'payments_transfer_id:{payout.shopify_id.rsplit("/", 1)[-1]}'
        payout.line_ids.unlink()
        lines = []
        for node in client.paginate(Q.BALANCE_TRANSACTIONS, {'query': query},
                                    ['shopifyPaymentsAccount', 'balanceTransactions']):
            order_gid = (node.get('associatedOrder') or {}).get('id')
            order = self.env['sale.order'].search(
                [('shopify_store_id', '=', store.id), ('shopify_order_id', '=', order_gid)], limit=1) if order_gid else False
            lines.append({
                'payout_id': payout.id, 'shopify_id': node['id'], 'kind': node.get('type'),
                'amount': _money(node.get('amount')), 'fee': _money(node.get('fee')), 'net': _money(node.get('net')),
                'order_ref': (node.get('associatedOrder') or {}).get('name'),
                'sale_order_id': order.id if order else False,
            })
        if lines:
            self.env['shopify.payout.line'].create(lines)
