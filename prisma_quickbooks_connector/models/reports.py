"""Checks and reports: open balances compared, journal summaries, QuickBooks reports read into Odoo and
set beside Odoo figures, daily summary mail."""
import logging
from collections import defaultdict
from datetime import timedelta

from markupsafe import Markup, escape

from odoo import _, api, fields, models
from odoo.tools import float_is_zero

from .qbo_extra import tracked
from ..lib.client import QboError
from .qbo_connection import month_bounds

_logger = logging.getLogger(__name__)
TOTALS_REASON = 'Totals differ'

REPORTS = [('ProfitAndLoss', 'Profit and loss'), ('BalanceSheet', 'Balance sheet'),
           ('TrialBalance', 'Trial balance'), ('AgedReceivables', 'Aged receivables'),
           ('AgedPayables', 'Aged payables'), ('CashFlow', 'Statement of cash flows'),
           ('CustomerBalance', 'Customer balances'), ('VendorBalance', 'Vendor balances'),
           ('GeneralLedger', 'General ledger')]


def flatten_report(data):
    """QuickBooks report JSON as (columns, rows); each row is dict(level, kind, label, values, account)."""
    columns = [c.get('ColTitle') or '' for c in ((data.get('Columns') or {}).get('Column') or [])]
    rows = []

    def walk(block, level):
        for row in (block or {}).get('Row') or []:
            header = (row.get('Header') or {}).get('ColData')
            if header:
                rows.append({'level': level, 'kind': 'header', 'label': header[0].get('value', ''),
                             'values': [c.get('value', '') for c in header[1:]], 'account': header[0].get('id')})
            data_cols = row.get('ColData')
            if data_cols:
                rows.append({'level': level, 'kind': 'data', 'label': data_cols[0].get('value', ''),
                             'values': [c.get('value', '') for c in data_cols[1:]], 'account': data_cols[0].get('id')})
            if row.get('Rows'):
                walk(row['Rows'], level + 1)
            summary = (row.get('Summary') or {}).get('ColData')
            if summary:
                rows.append({'level': level, 'kind': 'total', 'label': summary[0].get('value', ''),
                             'values': [c.get('value', '') for c in summary[1:]], 'account': None})
    walk(data.get('Rows'), 0)
    return columns, rows


def number(text):
    try:
        return float(str(text).replace(',', '')) if text not in (None, '') else 0.0
    except ValueError:
        return 0.0


class QboMismatch(models.Model):
    """An Odoo document whose open balance differs from QuickBooks."""
    _name = 'qbo.mismatch'
    _description = 'QuickBooks Balance Difference'
    _order = 'checked_at desc, id desc'

    connection_id = fields.Many2one('qbo.connection', 'QuickBooks company', required=True, ondelete='cascade',
                                    index=True,
                                    help='The QuickBooks company this record belongs to.')
    company_id = fields.Many2one(related='connection_id.company_id', store=True)
    move_id = fields.Many2one('account.move', 'Odoo document', ondelete='cascade', help='Odoo document.')
    partner_id = fields.Many2one(related='move_id.partner_id', store=True)
    qbo_type = fields.Char('QuickBooks type', help='QuickBooks entity of the document.')
    qbo_id = fields.Char('QuickBooks ID', help='ID of the document in QuickBooks.')
    odoo_balance = fields.Float('Open in Odoo', digits=(16, 2), help='Amount still open in Odoo.')
    qbo_balance = fields.Float('Open in QuickBooks', digits=(16, 2), help='Amount still open in QuickBooks.')
    difference = fields.Float(digits=(16, 2), help='Odoo less QuickBooks.')
    reason = fields.Char(help='Likely cause, for example a payment made on one side only.')
    state = fields.Selection([('open', 'Open'), ('closed', 'Solved')], default='open', required=True, index=True,
                             help='Open, or solved.')
    checked_at = fields.Datetime('Checked on', default=fields.Datetime.now, help='When the balances were compared.')

    def action_close(self):
        self.write({'state': 'closed'})
        return True

    def action_read_again(self):
        for rec in self:
            job = self.env['qbo.job'].enqueue(rec.connection_id, 'pull', qbo_type=rec.qbo_type, qbo_id=rec.qbo_id,
                                              topic='balance check')
            job.run()
        return True

    @api.model
    def check(self, connection):
        """Compare open balances of every linked invoice and bill with QuickBooks."""
        client = connection._client()
        open_qbo = {}
        for entity in ('Invoice', 'Bill'):
            key = 'invoices' if entity == 'Invoice' else 'bills'
            if connection[f'dir_{key}'] == 'off':
                continue
            for row in client.query(f"SELECT * FROM {entity} WHERE Balance > '0'", entity):
                open_qbo[(entity, str(row['Id']))] = float(row.get('Balance') or 0.0)
        Binding = self.env['qbo.binding']
        bindings = Binding.search([('connection_id', '=', connection.id), ('res_model', '=', 'account.move'),
                                   ('qbo_type', 'in', ('Invoice', 'Bill')), ('voided', '=', False)])
        self.search([('connection_id', '=', connection.id), ('state', '=', 'open')]).write({'state': 'closed'})
        found = 0
        for binding in bindings:
            move = self.env['account.move'].browse(binding.res_id).exists()
            if not move or move.state != 'posted':
                continue
            odoo_open = move.amount_residual
            qbo_open = open_qbo.get((binding.qbo_type, binding.qbo_id), 0.0)
            binding.qbo_balance = qbo_open
            if float_is_zero(odoo_open - qbo_open, precision_digits=2):
                continue
            reason = _('Paid in QuickBooks, open in Odoo') if not qbo_open else (
                _('Paid in Odoo, open in QuickBooks') if not odoo_open else _('Partly paid on one side'))
            self.create({'connection_id': connection.id, 'move_id': move.id, 'qbo_type': binding.qbo_type,
                         'qbo_id': binding.qbo_id, 'odoo_balance': odoo_open, 'qbo_balance': qbo_open,
                         'difference': odoo_open - qbo_open, 'reason': reason})
            found += 1
        return found + self.check_totals(connection, client)

    @api.model
    def check_totals(self, connection, client=None):
        """Compare the full total of each document sent in the last days with QuickBooks, to the cent.
        Never the open balance, so a part paid document with the same total is not flagged."""
        if not connection.totals_check_days:
            return 0
        client = client or connection._client()
        since = fields.Datetime.now() - timedelta(days=connection.totals_check_days)
        bindings = self.env['qbo.binding'].search([
            ('connection_id', '=', connection.id), ('res_model', '=', 'account.move'), ('origin', '=', 'odoo'),
            ('qbo_type', 'in', ('Invoice', 'CreditMemo', 'Bill', 'VendorCredit')), ('voided', '=', False),
            ('write_date', '>=', since)])
        found = 0
        by_type = defaultdict(list)
        for binding in bindings:
            by_type[binding.qbo_type].append(binding)
        for entity, rows in by_type.items():
            for start in range(0, len(rows), 100):
                chunk = rows[start:start + 100]
                ids = ', '.join(f"'{b.qbo_id}'" for b in chunk)
                totals = {str(r['Id']): float(r.get('TotalAmt') or 0.0)
                          for r in client.query(f'SELECT * FROM {entity} WHERE Id IN ({ids})', entity)}
                for binding in chunk:
                    move = self.env['account.move'].browse(binding.res_id).exists()
                    if not move or move.state != 'posted' or binding.qbo_id not in totals:
                        continue
                    qbo_total = totals[binding.qbo_id]
                    rounding = move.currency_id.rounding or 0.01
                    if float_is_zero(move.amount_total - qbo_total, precision_rounding=rounding):
                        if move.qbo_state == 'mismatch':
                            move.with_context(qbo_syncing=True).write({'qbo_state': 'sent', 'qbo_error': False})
                        self.search([('move_id', '=', move.id), ('state', '=', 'open'),
                                     ('reason', '=', TOTALS_REASON)]).write({'state': 'closed'})
                        continue
                    message = _('Odoo total %(odoo).2f, QuickBooks total %(qbo).2f (difference %(diff)+.2f). '
                                'Check the taxes and lines on both sides.', odoo=move.amount_total, qbo=qbo_total,
                                diff=move.amount_total - qbo_total)
                    move.with_context(qbo_syncing=True).write({'qbo_state': 'mismatch', 'qbo_error': message})
                    self.create({'connection_id': connection.id, 'move_id': move.id, 'qbo_type': entity,
                                 'qbo_id': binding.qbo_id, 'odoo_balance': move.amount_total,
                                 'qbo_balance': qbo_total, 'difference': move.amount_total - qbo_total,
                                 'reason': TOTALS_REASON})
                    found += 1
        return found

    @api.model
    @tracked('balances')
    def _cron_check(self):
        for connection in self.env['qbo.connection'].search([('state', '=', 'connected'), ('sync_active', '=', True)]):
            try:
                found = self.check(connection)
            except QboError as exc:
                _logger.warning('QuickBooks %s: balance check failed: %s', connection.id, exc)
                continue
            if found:
                connection._warn(_('QuickBooks: open balances differ'),
                                 _('%s documents have another open balance in QuickBooks. Open QuickBooks > '
                                   'Reports > Balances that differ.', found))


class QboEntrySummary(models.Model):
    """Journal entries of one journal and period sent to QuickBooks as one journal entry."""
    _name = 'qbo.entry.summary'
    _description = 'QuickBooks Journal Summary'
    _order = 'date_to desc, id desc'

    name = fields.Char(required=True, help='Name of the summary.')
    connection_id = fields.Many2one('qbo.connection', 'QuickBooks company', required=True, ondelete='cascade',
                                    help='The QuickBooks company this record belongs to.')
    journal_id = fields.Many2one('account.journal', required=True, help='Odoo journal summarised.')
    date_from = fields.Date(required=True, help='First day summarised.')
    date_to = fields.Date(required=True, help='Last day summarised.')
    move_ids = fields.Many2many('account.move', string='Entries', help='Odoo entries in the summary.')
    move_count = fields.Integer(compute='_compute_move_count', help='Number of entries summarised.')
    state = fields.Selection([('draft', 'To send'), ('sent', 'Sent')], default='draft', required=True,
                             help='Waiting, sent or failed.')
    qbo_id = fields.Char('QuickBooks journal entry', help='Journal entry made in QuickBooks.')

    def _compute_move_count(self):
        for rec in self:
            rec.move_count = len(rec.move_ids)

    @api.model
    def build(self, connection, today=None):
        """Make the summaries of periods that are over and queue them."""
        today = today or fields.Date.context_today(self)
        if connection.entry_mode == 'entry' or not connection.direction_out('entries'):
            return self.browse()
        done_moves = self.search([('connection_id', '=', connection.id)]).move_ids
        made = self.browse()
        for journal in connection.entry_journal_ids:
            domain = [('journal_id', '=', journal.id), ('state', '=', 'posted'), ('move_type', '=', 'entry'),
                      ('id', 'not in', done_moves.ids), ('date', '<', today)]
            if connection.sync_from:
                domain.append(('date', '>=', connection.sync_from))
            moves = self.env['account.move'].search(domain)
            export = self.env['qbo.export']
            moves = moves.filtered(lambda m: export.should_send_entry(connection, m))
            groups = defaultdict(lambda: self.env['account.move'])
            for move in moves:
                if connection.entry_mode == 'daily':
                    start = end = move.date
                else:
                    start, end = month_bounds(move.date)
                    if end >= today:
                        continue
                groups[(start, end)] |= move
            for (start, end), group in groups.items():
                label = start.strftime('%Y-%m-%d') if start == end else start.strftime('%Y-%m')
                summary = self.create({'name': f'{journal.code} {label}', 'connection_id': connection.id,
                                       'journal_id': journal.id, 'date_from': start, 'date_to': end,
                                       'move_ids': [(6, 0, group.ids)]})
                self.env['qbo.job'].enqueue(connection, 'entry_summary', summary, topic='schedule')
                made |= summary
        return made

    @api.model
    @tracked('summaries')
    def _cron_build(self):
        for connection in self.env['qbo.connection'].search([('state', '=', 'connected'), ('sync_active', '=', True),
                                                             ('entry_mode', '!=', 'entry')]):
            self.build(connection)
        self.env['qbo.job']._trigger_worker()


class QboReportWizard(models.TransientModel):
    """Read a QuickBooks report, show it, and set the trial balance beside Odoo."""
    _name = 'qbo.report.wizard'
    _description = 'QuickBooks Report'

    connection_id = fields.Many2one('qbo.connection', 'QuickBooks company', required=True,
                                    default=lambda s: s.env['qbo.connection'].search(
                                        [('company_id', '=', s.env.company.id), ('state', '=', 'connected')], limit=1),
                                    help='The QuickBooks company this record belongs to.')
    report = fields.Selection(REPORTS + [('tieout', 'Trial balance: QuickBooks beside Odoo')], required=True,
                              default='ProfitAndLoss',
                              help='QuickBooks report to read: profit and loss, balance sheet, trial balance...')
    date_from = fields.Date(default=lambda s: fields.Date.context_today(s).replace(month=1, day=1),
                            help='First day of the report.')
    date_to = fields.Date(default=fields.Date.context_today, help='Last day of the report.')
    accounting_method = fields.Selection([('Accrual', 'Accrual'), ('Cash', 'Cash')], default='Accrual',
                                         help='Accrual or cash basis.')
    columns_by = fields.Selection([('Total', 'Total only'), ('Month', 'Months'), ('Quarter', 'Quarters'),
                                   ('Year', 'Years'), ('Customers', 'Customers'), ('Vendors', 'Vendors'),
                                   ('Classes', 'Classes'), ('Departments', 'Locations')], 'Columns',
                                  default='Total',
                                  help='Total only, or a column per month, quarter or year.')
    only_differences = fields.Boolean('Only accounts that differ', default=True,
                                      help='Show only accounts whose Odoo and QuickBooks amounts differ.')
    result_html = fields.Html('Result', sanitize=False, readonly=True,
                              help='The report, with Odoo amounts beside QuickBooks.')
    difference_total = fields.Float(readonly=True, digits=(16, 2), help='Total of the differences.')

    def action_run(self):
        self.ensure_one()
        client = self.connection_id._client()
        if self.report == 'tieout':
            self._tieout(client)
        else:
            params = {'start_date': fields.Date.to_string(self.date_from), 'end_date': fields.Date.to_string(
                self.date_to), 'accounting_method': self.accounting_method}
            if self.report in ('ProfitAndLoss', 'BalanceSheet', 'CashFlow') and self.columns_by != 'Total':
                params['summarize_column_by'] = self.columns_by
            if self.report in ('AgedReceivables', 'AgedPayables'):
                params = {'report_date': fields.Date.to_string(self.date_to)}
            data = client.report(self.report, **params)
            self.result_html = self._html(*flatten_report(data), title=(data.get('Header') or {}).get('ReportName'))
        return {'type': 'ir.actions.act_window', 'res_model': self._name, 'res_id': self.id, 'view_mode': 'form',
                'target': 'new', 'name': _('QuickBooks report')}

    def _html(self, columns, rows, title=None):
        head = ''.join(f'<th class="text-end">{escape(c)}</th>' if i else f'<th>{escape(c)}</th>'
                       for i, c in enumerate(columns))
        body = []
        for row in rows:
            style = 'fw-bold' if row['kind'] in ('header', 'total') else ''
            pad = 12 * row['level']
            cells = ''.join(f'<td class="text-end">{escape(v)}</td>' for v in row['values'])
            body.append(f'<tr class="{style}"><td style="padding-left:{pad + 4}px">{escape(row["label"])}</td>'
                        f'{cells}</tr>')
        caption = f'<h4>{escape(title)}</h4>' if title else ''
        return Markup(f'{caption}<table class="table table-sm table-striped o_qbo_report"><thead><tr>{head}</tr>'
                      f'</thead><tbody>{"".join(body)}</tbody></table>')

    def _odoo_balances(self, accounts, end):
        if not accounts:
            return {}
        groups = self.env['account.move.line']._read_group(
            [('account_id', 'in', accounts.ids), ('parent_state', '=', 'posted'), ('date', '<=', end),
             ('company_id', '=', self.connection_id.company_id.id)], ['account_id'], ['balance:sum'])
        return {account.id: total for account, total in groups}

    def _tieout(self, client):
        data = client.report('TrialBalance', end_date=fields.Date.to_string(self.date_to),
                             start_date=fields.Date.to_string(self.date_to.replace(month=1, day=1)),
                             accounting_method=self.accounting_method)
        _columns, rows = flatten_report(data)
        Map = self.env['qbo.account.map']
        lines = []
        mapped = {}
        for row in rows:
            if row['kind'] != 'data' or not row['account']:
                continue
            entry = Map.by_qbo(self.connection_id, row['account'])
            values = row['values'] + ['', '']
            qbo_balance = number(values[0]) - number(values[1])
            lines.append((row['label'], entry, qbo_balance))
            if entry.account_id:
                mapped[entry.account_id.id] = entry.account_id
        odoo = self._odoo_balances(self.env['account.account'].browse(list(mapped)), self.date_to)
        body = []
        total_diff = 0.0
        for label, entry, qbo_balance in lines:
            account = entry.account_id
            odoo_balance = odoo.get(account.id, 0.0) if account else 0.0
            diff = round(odoo_balance - qbo_balance, 2)
            total_diff += abs(diff)
            if self.only_differences and float_is_zero(diff, precision_digits=2) and account:
                continue
            odoo_label = account.display_name if account else _('not mapped')
            css = 'text-danger' if diff or not account else ''
            body.append(f'<tr class="{css}"><td>{escape(label)}</td><td>{escape(odoo_label)}</td>'
                        f'<td class="text-end">{qbo_balance:,.2f}</td><td class="text-end">{odoo_balance:,.2f}</td>'
                        f'<td class="text-end">{diff:,.2f}</td></tr>')
        if not body:
            body.append(f'<tr><td colspan="5">{escape(_("Every mapped account agrees."))}</td></tr>')
        head = ''.join(f'<th>{escape(t)}</th>' for t in (_('QuickBooks account'), _('Odoo account'),
                                                         _('QuickBooks'), _('Odoo'), _('Difference')))
        self.difference_total = total_diff
        self.result_html = Markup(
            f'<h4>{escape(_("Trial balance on %s", self.date_to))}</h4><table class="table table-sm o_qbo_report">'
            f'<thead><tr>{head}</tr></thead><tbody>{"".join(body)}</tbody></table>')

    def action_print(self):
        self.ensure_one()
        if not self.result_html:
            self.action_run()
        return self.env.ref('prisma_quickbooks_connector.action_report_qbo_report').report_action(self)


class QboCutoverWizard(models.TransientModel):
    """Opening balances from QuickBooks on a cut over date, the way the implementation guide sets out:
    open invoices and bills come one by one, everything else as one journal entry, and the receivable
    and payable lines go to a clearing account that nets to zero."""
    _name = 'qbo.cutover.wizard'
    _description = 'QuickBooks Opening Balances'

    connection_id = fields.Many2one('qbo.connection', 'QuickBooks company', required=True,
                                    help='The QuickBooks company this record belongs to.')
    company_id = fields.Many2one(related='connection_id.company_id')
    cutover_date = fields.Date('Cut over date', required=True,
                               default=lambda s: fields.Date.context_today(s).replace(day=1) - timedelta(days=1),
                               help='Day from which Odoo keeps the books; balances on the day before are read.')
    journal_id = fields.Many2one('account.journal', 'Journal', required=True,
                                 domain="[('type', '=', 'general'), ('company_id', '=', company_id)]",
                                 help='Journal of the opening entry.')
    clearing_account_id = fields.Many2one('account.account', 'Clearing account', required=True,
                                          domain="[('company_ids', 'in', company_id)]",
                                          help='Receivable and payable balances land here, because the open invoices '
                                               'and bills are read one by one. After both steps it is zero.')
    import_open_items = fields.Boolean('Also read open invoices and bills', default=True,
                                       help='Invoices and bills still open on that day are read one by one, so they '
                                            'can be paid in Odoo.')
    result = fields.Text(readonly=True, help='What was read.')

    def action_run(self):
        self.ensure_one()
        connection = self.connection_id
        client = connection._client()
        data = client.report('TrialBalance', end_date=fields.Date.to_string(self.cutover_date),
                             start_date=fields.Date.to_string(self.cutover_date.replace(month=1, day=1)),
                             accounting_method='Accrual')
        _columns, rows = flatten_report(data)
        Map = self.env['qbo.account.map']
        lines = []
        missing = []
        for row in rows:
            if row['kind'] != 'data' or not row['account']:
                continue
            values = row['values'] + ['', '']
            balance = number(values[0]) - number(values[1])
            if float_is_zero(balance, precision_digits=2):
                continue
            entry = Map.by_qbo(connection, row['account'])
            account = entry.account_id
            if not account:
                missing.append(row['label'])
                continue
            if account.account_type in ('asset_receivable', 'liability_payable'):
                account = self.clearing_account_id
            lines.append((0, 0, {'name': _('Opening balance: %s', row['label']), 'account_id': account.id,
                                 'debit': balance if balance > 0 else 0.0, 'credit': -balance if balance < 0 else 0.0}))
        if missing:
            self.result = _('Map these QuickBooks accounts first: %s', ', '.join(missing))
            return self._reopen()
        total = round(sum(ln[2]['debit'] - ln[2]['credit'] for ln in lines), 2)
        if total:
            lines.append((0, 0, {'name': _('Rounding'), 'account_id': self.clearing_account_id.id,
                                 'debit': -total if total < 0 else 0.0, 'credit': total if total > 0 else 0.0}))
        move = self.env['account.move'].with_context(qbo_syncing=True).create({
            'move_type': 'entry', 'journal_id': self.journal_id.id, 'date': self.cutover_date,
            'ref': _('Opening balances from QuickBooks'), 'line_ids': lines})
        notes = [_('Opening entry %s made (draft).', move.display_name)]
        if self.import_open_items:
            Import = self.env['qbo.import']
            count = 0
            for entity in ('Invoice', 'Bill', 'CreditMemo', 'VendorCredit'):
                count += Import.queue_entity(connection, entity, where="Balance > '0'" if entity in (
                    'Invoice', 'Bill') else None, topic='opening balances')
            notes.append(_('%s open documents queued for reading.', count))
        self.result = '\n'.join(notes)
        return self._reopen()

    def _reopen(self):
        return {'type': 'ir.actions.act_window', 'res_model': self._name, 'res_id': self.id, 'view_mode': 'form',
                'target': 'new'}


class QboDailySummary(models.AbstractModel):
    _name = 'qbo.daily.summary'
    _description = 'QuickBooks daily summary'

    @api.model
    @tracked('daily_mail')
    def _cron_send(self):
        yesterday = fields.Datetime.now() - timedelta(days=1)
        template = self.env.ref('prisma_quickbooks_connector.mail_template_daily_summary', raise_if_not_found=False)
        for connection in self.env['qbo.connection'].search([('state', '=', 'connected'), ('daily_summary', '=', True)]):
            Job = self.env['qbo.job']
            stats = {
                'sent': Job.search_count([('connection_id', '=', connection.id), ('direction', '=', 'out'),
                                          ('state', '=', 'done'), ('done_at', '>=', yesterday)]),
                'read': Job.search_count([('connection_id', '=', connection.id), ('direction', '=', 'in'),
                                          ('state', '=', 'done'), ('done_at', '>=', yesterday)]),
                'attention': connection.job_attention_count,
            }
            if template:
                template.with_context(qbo_stats=stats).send_mail(connection.id, force_send=False)
