import base64
import csv
import io

from markupsafe import Markup, escape

from odoo import _, api, fields, models
from odoo.exceptions import UserError

try:
    from odoo.tools.binary import BinaryBytes
except ImportError:  # older Odoo keeps binary values as base64 text
    BinaryBytes = None


def file_value(raw):
    return BinaryBytes(raw) if BinaryBytes else base64.b64encode(raw).decode()


IMPORT_ENTITIES = [
    ('Customer', 'imp_customers'), ('Vendor', 'imp_vendors'), ('Item', 'imp_items'), ('Invoice', 'imp_invoices'),
    ('CreditMemo', 'imp_credit_memos'), ('Bill', 'imp_bills'), ('VendorCredit', 'imp_vendor_credits'),
    ('SalesReceipt', 'imp_sales_receipts'), ('RefundReceipt', 'imp_sales_receipts'),
    ('JournalEntry', 'imp_entries'), ('Purchase', 'imp_expenses'), ('Deposit', 'imp_expenses'),
    ('Transfer', 'imp_expenses'), ('Payment', 'imp_payments'), ('BillPayment', 'imp_bill_payments'),
]
NAME_LISTS = ('Customer', 'Vendor', 'Item')


class QboSetupWizard(models.TransientModel):
    """Step by step: keys, connection, lists, mapping, choices. Each step shows what is left."""
    _name = 'qbo.setup.wizard'
    _description = 'QuickBooks Setup'

    connection_id = fields.Many2one('qbo.connection', required=True, ondelete='cascade',
                                    help='The QuickBooks company this record belongs to.')
    status_html = fields.Html(compute='_compute_status', sanitize=False, help='What is done and what is left.')
    all_done = fields.Boolean(compute='_compute_status', help='Every step is done.')

    def _steps(self):
        self.ensure_one()
        connection = self.connection_id
        config = self.env['qbo.config']
        suffix = '_sandbox' if connection.environment == 'sandbox' else ''
        keys = bool(connection.sudo().client_id or config.get('client_id' + suffix))
        unmapped_accounts = self.env['qbo.account.map'].search_count([('connection_id', '=', connection.id),
                                                                      ('is_mapped', '=', False),
                                                                      ('active_in_qbo', '=', True)])
        unmapped_taxes = self.env['qbo.tax.map'].search_count([('connection_id', '=', connection.id),
                                                               ('is_mapped', '=', False), ('active_in_qbo', '=', True)])
        bank_journals = self.env['account.journal'].search([('type', 'in', ('bank', 'cash', 'credit')),
                                                            ('company_id', '=', connection.company_id.id)])
        unmapped_banks = bank_journals.filtered(lambda j: not self.env['qbo.account.map'].search_count(
            [('connection_id', '=', connection.id), ('account_id', '=', j.default_account_id.id)]))
        return [
            (_('Intuit app keys in Settings'), keys, _('Settings > QuickBooks > Intuit app')),
            (_('Connected to QuickBooks'), connection.state == 'connected', _('Press Connect')),
            (_('Lists read (accounts, taxes, terms, classes)'), bool(connection.last_reference_sync),
             _('Press Read lists')),
            (_('Every QuickBooks account mapped'), connection.state == 'connected' and not unmapped_accounts,
             _('%s left: Mapping > Accounts, or Auto map', unmapped_accounts)),
            (_('Every QuickBooks tax code mapped'), connection.state == 'connected' and not unmapped_taxes,
             _('%s left: Mapping > Taxes', unmapped_taxes)),
            (_('Bank journals mapped to QuickBooks bank accounts'), not unmapped_banks or bool(
                connection.payment_account_id.qbo_id), _('Map: %s', ', '.join(unmapped_banks.mapped('name')))),
            (_('Sync choices reviewed'), connection.setup_done, _('Check the tabs of the QuickBooks company')),
        ]

    @api.depends('connection_id')
    def _compute_status(self):
        for rec in self:
            rows = []
            done_all = True
            for label, done, hint in rec._steps():
                done_all = done_all and done
                mark = '&#10003;' if done else '&#9675;'
                css = 'text-success' if done else 'text-muted'
                rows.append(f'<tr><td class="{css}" style="width:2em">{mark}</td><td>{escape(label)}</td>'
                            f'<td class="text-muted">{"" if done else escape(hint)}</td></tr>')
            rec.status_html = Markup(f'<table class="table table-sm">{"".join(rows)}</table>')
            rec.all_done = done_all

    def _action(self):
        return {'type': 'ir.actions.act_window', 'res_model': self._name, 'res_id': self.id, 'view_mode': 'form',
                'target': 'new', 'name': _('QuickBooks setup')}

    def action_connect(self):
        return self.connection_id.action_connect()

    def action_read_lists(self):
        self.connection_id.action_refresh_lists()
        return self._action()

    def action_auto_map(self):
        connection = self.connection_id
        self.env['qbo.account.map'].search([('connection_id', '=', connection.id)]).auto_map()
        self.env['qbo.tax.map'].search([('connection_id', '=', connection.id)]).auto_map()
        self.env['qbo.term.map'].search([('connection_id', '=', connection.id)]).auto_map()
        return self._action()

    def action_open_accounts(self):
        return self.connection_id.action_open_account_map()

    def action_open_taxes(self):
        return self.connection_id.action_open_tax_map()

    def action_finish(self):
        self.connection_id.setup_done = True
        return {'type': 'ir.actions.act_window', 'res_model': 'qbo.connection', 'res_id': self.connection_id.id,
                'view_mode': 'form', 'target': 'current'}


class QboImportWizard(models.TransientModel):
    """Read records from QuickBooks: lists only, open items, or history between two dates."""
    _name = 'qbo.import.wizard'
    _description = 'Read from QuickBooks'

    connection_id = fields.Many2one('qbo.connection', 'QuickBooks company', required=True,
                                    default=lambda s: s.env['qbo.connection'].search(
                                        [('company_id', '=', s.env.company.id), ('state', '=', 'connected')], limit=1),
                                    help='The QuickBooks company this record belongs to.')
    scope = fields.Selection([('all', 'Everything'), ('open', 'Open invoices and bills only'),
                              ('dates', 'Dated between')], default='dates', required=True,
                             help='Changed since the last check, a date range, or everything.')
    date_from = fields.Date(default=lambda s: fields.Date.context_today(s).replace(month=1, day=1),
                            help='Start of the range.')
    date_to = fields.Date(default=fields.Date.context_today, help='End of the range.')
    imp_customers = fields.Boolean('Customers', default=True, help='Read customers.')
    imp_vendors = fields.Boolean('Vendors', default=True, help='Read vendors.')
    imp_items = fields.Boolean('Products and services', default=True, help='Read products and services.')
    imp_invoices = fields.Boolean('Invoices', help='Read invoices.')
    imp_credit_memos = fields.Boolean('Credit notes', help='Read credit notes.')
    imp_bills = fields.Boolean('Bills', help='Read bills.')
    imp_vendor_credits = fields.Boolean('Vendor credits', help='Read vendor credits.')
    imp_payments = fields.Boolean('Customer payments', help='Read customer payments.')
    imp_bill_payments = fields.Boolean('Vendor payments', help='Read vendor payments.')
    imp_entries = fields.Boolean('Journal entries', help='Read journal entries.')
    imp_sales_receipts = fields.Boolean('Sales receipts and refunds', help='Read sales receipts and refund receipts.')
    imp_expenses = fields.Boolean('Expenses, deposits and transfers',
                                  help='Read expenses, checks, deposits and transfers.')
    run_now = fields.Boolean('Run now', help='Off: the queue works through them in the background.')
    result = fields.Text(readonly=True, help='What was read.')

    def action_import(self):
        self.ensure_one()
        connection = self.connection_id
        if connection.state != 'connected':
            raise UserError(_('Connect the QuickBooks company first.'))
        self.env['qbo.reference'].refresh_all(connection)
        Import = self.env['qbo.import']
        notes = []
        for entity, field in IMPORT_ENTITIES:
            if not self[field]:
                continue
            where = None
            if entity not in NAME_LISTS:
                if self.scope == 'open':
                    if entity not in ('Invoice', 'Bill'):
                        continue
                    where = "Balance > '0'"
                elif self.scope == 'dates':
                    parts = []
                    if self.date_from:
                        parts.append(f"TxnDate >= '{fields.Date.to_string(self.date_from)}'")
                    if self.date_to:
                        parts.append(f"TxnDate <= '{fields.Date.to_string(self.date_to)}'")
                    where = ' AND '.join(parts) or None
            count = Import.queue_entity(connection, entity, where, topic='import', run_now=self.run_now)
            notes.append(f'{entity}: {count}')
        self.result = _('Queued for reading:\n%s', '\n'.join(notes) or _('nothing chosen'))
        return {'type': 'ir.actions.act_window', 'res_model': self._name, 'res_id': self.id, 'view_mode': 'form',
                'target': 'new'}


class QboSendWizard(models.TransientModel):
    """Send documents that are older than "Documents dated from", or that were left out."""
    _name = 'qbo.send.wizard'
    _description = 'Send existing documents to QuickBooks'

    connection_id = fields.Many2one('qbo.connection', 'QuickBooks company', required=True,
                                    default=lambda s: s.env['qbo.connection'].search(
                                        [('company_id', '=', s.env.company.id), ('state', '=', 'connected')], limit=1),
                                    help='The QuickBooks company this record belongs to.')
    date_from = fields.Date(required=True, default=lambda s: fields.Date.context_today(s).replace(day=1),
                            help='Documents dated from this day.')
    date_to = fields.Date(required=True, default=fields.Date.context_today, help='Documents dated until this day.')
    send_invoices = fields.Boolean('Invoices and credit notes', default=True, help='Send invoices and credit notes.')
    send_bills = fields.Boolean('Bills and refunds', default=True, help='Send vendor bills and refunds.')
    send_payments = fields.Boolean('Payments', default=True, help='Send payments.')
    send_entries = fields.Boolean('Journal entries', help='Send journal entries.')
    send_contacts = fields.Boolean('Contacts of these documents first', default=True,
                                   help='Send the contacts of these documents first.')
    resend = fields.Boolean('Also send again what is already in QuickBooks',
                            help='Documents already in QuickBooks are sent again with their changes.')
    result = fields.Text(readonly=True, help='What was queued.')

    def action_send(self):
        self.ensure_one()
        connection = self.connection_id
        Export = self.env['qbo.export']
        Binding = self.env['qbo.binding']
        domain = [('company_id', '=', connection.company_id.id), ('state', '=', 'posted'),
                  ('date', '>=', self.date_from), ('date', '<=', self.date_to)]
        types = []
        if self.send_invoices:
            types += ['out_invoice', 'out_refund']
        if self.send_bills:
            types += ['in_invoice', 'in_refund']
        if self.send_entries:
            types.append('entry')
        moves = self.env['account.move'].search(domain + [('move_type', 'in', types)]) if types else \
            self.env['account.move']
        count = 0
        for move in moves.sorted(lambda m: (m.date, m.id)):
            if not self.resend and Binding.search_count([('connection_id', '=', connection.id),
                                                         ('res_model', '=', 'account.move'), ('res_id', '=', move.id)]):
                continue
            if move.move_type == 'entry':
                if move.journal_id not in connection.entry_journal_ids:
                    continue
            elif not Export.should_send_move(connection, move, forced=True):
                continue
            Export.queue_record(connection, move, forced=True, topic='send existing')
            count += 1
        if self.send_payments:
            payments = self.env['account.payment'].search([('company_id', '=', connection.company_id.id),
                                                           ('state', 'in', ('paid', 'reconciled', 'in_process')),
                                                           ('date', '>=', self.date_from),
                                                           ('date', '<=', self.date_to)])
            for payment in payments:
                if not self.resend and Binding.search_count([('connection_id', '=', connection.id),
                                                             ('res_model', '=', 'account.payment'),
                                                             ('res_id', '=', payment.id)]):
                    continue
                job = Export.queue_record(connection, payment, topic='send existing')
                job.priority = -1
                count += 1
        self.env['qbo.job']._trigger_worker()
        self.result = _('%s documents queued. Follow them in QuickBooks > Queue.', count)
        return {'type': 'ir.actions.act_window', 'res_model': self._name, 'res_id': self.id, 'view_mode': 'form',
                'target': 'new'}


class QboMappingFile(models.TransientModel):
    """Download the account and tax mapping as a spreadsheet file, fill it, load it back."""
    _name = 'qbo.mapping.file'
    _description = 'QuickBooks mapping file'

    connection_id = fields.Many2one('qbo.connection', 'QuickBooks company', required=True,
                                    help='The QuickBooks company this record belongs to.')
    what = fields.Selection([('accounts', 'Accounts'), ('taxes', 'Taxes')], default='accounts', required=True,
                            help='What the file maps: accounts, tax codes, products...')
    data = fields.Binary('File', help='CSV file with a QuickBooks column and an Odoo column.')
    filename = fields.Char(help='Name of the file.')
    result = fields.Text(readonly=True, help='What the file changed.')

    def action_download(self):
        self.ensure_one()
        out = io.StringIO()
        writer = csv.writer(out)
        if self.what == 'accounts':
            writer.writerow(['qbo_id', 'qbo_number', 'qbo_name', 'qbo_type', 'odoo_code'])
            for entry in self.env['qbo.account.map'].search([('connection_id', '=', self.connection_id.id)]):
                writer.writerow([entry.qbo_id, entry.number or '', entry.name, entry.account_type or '',
                                 entry.account_id.code or ''])
        else:
            writer.writerow(['qbo_id', 'qbo_name', 'rates', 'odoo_sales_taxes', 'odoo_purchase_taxes', 'no_tax'])
            for entry in self.env['qbo.tax.map'].search([('connection_id', '=', self.connection_id.id)]):
                writer.writerow([entry.qbo_id, entry.name, entry.rates_label or '',
                                 ';'.join(entry.sale_tax_ids.mapped('name')),
                                 ';'.join(entry.purchase_tax_ids.mapped('name')), 'yes' if entry.no_tax else ''])
        self.write({'data': file_value(out.getvalue().encode('utf-8-sig')),
                    'filename': f'QuickBooks {self.what} mapping.csv'})
        return {'type': 'ir.actions.act_window', 'res_model': self._name, 'res_id': self.id, 'view_mode': 'form',
                'target': 'new'}

    def action_load(self):
        self.ensure_one()
        if not self.data:
            raise UserError(_('Choose the filled file first.'))
        raw = self.data.content if hasattr(self.data, 'content') else base64.b64decode(self.data)
        text = raw.decode('utf-8-sig')
        rows = list(csv.DictReader(io.StringIO(text)))
        company = self.connection_id.company_id
        done, skipped = 0, []
        for row in rows:
            if self.what == 'accounts':
                entry = self.env['qbo.account.map'].by_qbo(self.connection_id, row.get('qbo_id'))
                code = (row.get('odoo_code') or '').strip()
                if not entry or not code:
                    continue
                account = self.env['account.account'].with_company(company).search(
                    [('code', '=', code), ('company_ids', 'in', company.id)], limit=1)
                if not account:
                    skipped.append(code)
                    continue
                entry.account_id = account
            else:
                entry = self.env['qbo.tax.map'].by_qbo(self.connection_id, row.get('qbo_id'))
                if not entry:
                    continue
                Tax = self.env['account.tax'].with_company(company)
                for column, field, use in (('odoo_sales_taxes', 'sale_tax_ids', 'sale'),
                                           ('odoo_purchase_taxes', 'purchase_tax_ids', 'purchase')):
                    names = [n.strip() for n in (row.get(column) or '').split(';') if n.strip()]
                    taxes = Tax.search([('name', 'in', names), ('type_tax_use', '=', use),
                                        ('company_id', '=', company.id)]) if names else Tax
                    if names and len(taxes) < len(names):
                        skipped.extend(set(names) - set(taxes.mapped('name')))
                    entry[field] = taxes
                entry.no_tax = (row.get('no_tax') or '').strip().lower() in ('yes', 'y', '1', 'true')
            done += 1
        self.result = _('%(done)s lines loaded.', done=done) + (
            '\n' + _('Not found in Odoo: %s', ', '.join(skipped)) if skipped else '')
        return {'type': 'ir.actions.act_window', 'res_model': self._name, 'res_id': self.id, 'view_mode': 'form',
                'target': 'new'}
