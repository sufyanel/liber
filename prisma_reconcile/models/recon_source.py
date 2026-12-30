import base64
import csv
import io
import json
import logging
import re
from collections import defaultdict
from datetime import date, datetime, time, timedelta

import pytz
from dateutil.relativedelta import relativedelta

from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.fields import Domain
from odoo.tools import html_escape
from odoo.tools.safe_eval import safe_eval, datetime as safe_datetime, dateutil as safe_dateutil

_logger = logging.getLogger(__name__)

NUMERIC = ('integer', 'float', 'monetary')
GROUPABLE = ('many2one', 'char', 'selection', 'boolean', 'integer', 'date', 'datetime', 'many2many', 'text')
DRILL_IDS_LIMIT = 2000
NUMBER_RE = re.compile(r'^\(?-?[\d\s.,]*\d[\d\s.,]*\)?-?$')


def column_identifier(name):
    ident = re.sub(r'\W+', '_', str(name or '').strip().lower()).strip('_')
    if not ident or ident[0].isdigit():
        ident = 'c_' + ident
    return ident


def binary_bytes(value):
    """Raw bytes of a binary field value (Odoo 20 BinaryValue, or base64 in Odoo 19)."""
    if not value:
        return b''
    if hasattr(value, 'content'):
        return value.content
    if isinstance(value, str):
        value = value.encode()
    return base64.b64decode(value)


def bucket_label(value, granularity):
    """Label of the period a date belongs to."""
    if not value or not granularity or granularity == 'none':
        return ''
    if isinstance(value, datetime):
        value = value.date()
    if isinstance(value, str):
        try:
            value = fields.Date.to_date(value[:10])
        except ValueError:
            return value
    if granularity == 'day':
        return value.isoformat()
    if granularity == 'week':
        iso = value.isocalendar()
        return '%04d-W%02d' % (iso[0], iso[1])
    if granularity == 'month':
        return '%04d-%02d' % (value.year, value.month)
    if granularity == 'quarter':
        return '%04d-Q%d' % (value.year, (value.month - 1) // 3 + 1)
    return '%04d' % value.year


class ReconSource(models.Model):
    _name = 'recon.source'
    _description = 'Reconciliation Side'
    _order = 'sequence, id'

    comparison_id = fields.Many2one('recon.comparison', required=True, ondelete='cascade', index=True)
    sequence = fields.Integer(default=10)
    name = fields.Char(required=True, help='What this source is, for example General ledger, Stock valuation, Bank statement.')
    advanced = fields.Boolean(related='comparison_id.advanced')
    letter = fields.Char(compute='_compute_letter', help='A for the base source, then B, C and so on.')
    is_base = fields.Boolean(compute='_compute_letter', string='Base Source')
    source_type = fields.Selection([
        ('model', 'Odoo Records'),
        ('file', 'Uploaded File'),
        ('sql', 'SQL Query'),
        ('remote', 'Another Odoo Database'),
        ('report', 'Accounting Report'),
        ('constant', 'Fixed Value'),
    ], default='model', required=True, string='Source')
    note = fields.Text(help='Where the data comes from and anything to know about it.')
    merge_into_id = fields.Many2one('recon.source', string='Add to Side', ondelete='set null',
                                    domain="[('comparison_id', '=', comparison_id), ('id', '!=', id), ('merge_into_id', '=', False)]",
                                    help='Add the numbers of this source to another source instead of showing it as its '
                                         'own column, for example moves in plus moves out.')

    # Odoo records
    model_id = fields.Many2one('ir.model', string='Model', ondelete='cascade', domain="[('transient', '=', False)]")
    model_name = fields.Char(related='model_id.model', string='Model Name')
    domain = fields.Char(default='[]', help='Which records to take. date_from, date_to, company_ids, context_today, '
                                             'datetime and relativedelta can be used in the domain.')
    date_path = fields.Char(string='Date Field', help='Field (or column) used for the period filter and period buckets.')
    date_mode = fields.Selection([
        ('inherit', 'As on the Reconciliation'),
        ('period', 'In the Period'),
        ('as_of', 'Up to Period End'),
        ('none', 'No Date Filter'),
    ], default='inherit', required=True)
    company_path = fields.Char(string='Company Field', compute='_compute_company_path', store=True, readonly=False)
    context_expr = fields.Char(string='Context',
                               help='Extra context, as a Python dictionary, for values that depend on it. Example for '
                                    'stock value at the end of the period: {"to_date": date_to}')
    compute_mode = fields.Selection([
        ('auto', 'Automatic'),
        ('group', 'Grouped (Fast)'),
        ('records', 'Record by Record (Slower)'),
    ], default='auto', required=True,
        help='Automatic groups in the database when every field is stored, otherwise reads record by record.')
    record_limit = fields.Integer(default=200000, help='Largest number of records read record by record.')
    as_superuser = fields.Boolean(string='Read with Full Access',
                                  help='Read every record whatever the rights of the user running the comparison.')

    # Journal items helpers
    is_move_line = fields.Boolean(compute='_compute_is_move_line')
    account_ids = fields.Many2many('account.account', string='Accounts')
    account_codes = fields.Char(string='Account Codes Starting with', help='Comma separated, for example 12, 1400, 2100.')
    account_type_filter = fields.Char(string='Account Types', help='Comma separated technical types, for example '
                                                                    'asset_receivable, liability_payable.')
    journal_ids = fields.Many2many('account.journal', string='Journals')
    posted_only = fields.Boolean(default=True, help='Only posted journal entries.')

    # File
    file_data = fields.Binary(string='File', attachment=True)
    file_name = fields.Char()
    sheet_name = fields.Char(help='Excel sheet to read. The first sheet is used when empty.')
    header_row = fields.Integer(default=1, help='Row that holds the column titles.')
    delimiter = fields.Selection([('auto', 'Detect'), (',', 'Comma'), (';', 'Semicolon'), ('\t', 'Tab'), ('|', 'Pipe')],
                                 default='auto')
    decimal_separator = fields.Selection([('.', 'Dot'), (',', 'Comma')], default='.')
    date_format = fields.Char(help='For example %d/%m/%Y. Common formats are detected when empty.')
    file_currency_id = fields.Many2one('res.currency', string='File Currency',
                                       help='Amounts in the file are converted from this currency when the comparison has a currency.')
    row_filter = fields.Char(help='Keep only rows for which this expression is true, for example status == "posted".')
    file_columns = fields.Text(compute='_compute_file_columns', string='Columns Found')

    # SQL
    sql_query = fields.Text(help='A SELECT query. Use %(date_from)s, %(date_to)s and %(company_ids)s as parameters. '
                                 'Refer to the column names in the keys and measures.')

    # Another Odoo database
    remote_url = fields.Char(string='URL', help='For example https://mycompany.odoo.com')
    remote_db = fields.Char(string='Database')
    remote_login = fields.Char(string='Login')
    remote_key = fields.Char(string='API Key or Password', groups='prisma_reconcile.group_recon_manager')
    remote_model = fields.Char(string='Remote Model')
    remote_domain = fields.Char(default='[]')

    # Accounting report
    report_id = fields.Many2one('account.report', string='Report',
                                help='Needs the Accounting reports app. Keys: "line" (line code or name), "account" '
                                     '(accounts of unfolded lines) or "name". Measures: the column, for example balance.')
    report_unfold = fields.Boolean(string='Unfold to Accounts', help='Read the account lines under each report line.')
    report_line_codes = fields.Char(string='Only These Line Codes', help='Comma separated report line codes, for example TA, LE.')
    report_all_entries = fields.Boolean(string='Include Draft Entries')

    key_ids = fields.One2many('recon.source.key', 'source_id', string='Group By', copy=True)
    measure_ids = fields.One2many('recon.source.measure', 'source_id', string='Measures', copy=True)
    reference_path = fields.Char(string='Reference Field', help='The invoice number, order or payment reference of each record. Used to match transactions and to pair the records behind a difference.')
    label_path = fields.Char(string='Description Field', help='A short text for each record, shown in transaction matching and when records are paired.')
    last_preview = fields.Html(readonly=True, sanitize=False)

    @api.depends('sequence', 'merge_into_id', 'comparison_id.source_ids')
    def _compute_letter(self):
        for comparison in self.comparison_id:
            columns = comparison._column_sources()
            for i, src in enumerate(columns):
                src.letter = chr(65 + i) if i < 26 else str(i + 1)
                src.is_base = i == 0
            for src in comparison.source_ids - columns:
                target = src.merge_into_id
                src.letter = '%s (added)' % (chr(65 + list(columns).index(target)) if target in columns else '?')
                src.is_base = False
        for src in self.filtered(lambda s: not s.comparison_id):
            src.letter, src.is_base = 'A', True

    @api.depends('model_id')
    def _compute_company_path(self):
        for src in self:
            if src.model_id and src.model_id.model in self.env:
                fields_ = self.env[src.model_id.model]._fields
                src.company_path = 'company_id' if 'company_id' in fields_ else False

    @api.depends('model_id')
    def _compute_is_move_line(self):
        for src in self:
            src.is_move_line = src.model_id.model == 'account.move.line'

    @api.depends('file_data', 'sheet_name', 'header_row', 'delimiter')
    def _compute_file_columns(self):
        for src in self:
            src.file_columns = False
            if src.source_type == 'file' and src.file_data:
                try:
                    header, rows = src._read_file(limit=3)
                    src.file_columns = ', '.join('%s (%s)' % (h, column_identifier(h)) for h in header)
                except Exception as exc:  # noqa: BLE001 - shown to the user
                    src.file_columns = self.env._('Could not read the file: %s', exc)

    @api.constrains('sql_query', 'source_type')
    def _check_sql(self):
        for src in self.filtered(lambda s: s.source_type == 'sql'):
            if not self.env.user.has_group('base.group_system') and not self.env.su:
                raise AccessError(self.env._('Only administrators can use SQL Query sides.'))
            query = (src.sql_query or '').strip().rstrip(';').lower()
            if query and not (query.startswith('select') or query.startswith('with')):
                raise ValidationError(self.env._('The SQL query must start with SELECT or WITH.'))
            if ';' in query:
                raise ValidationError(self.env._('Only one SQL statement is allowed.'))

    # ------------------------------------------------------------------
    # Evaluation helpers
    # ------------------------------------------------------------------
    def _eval_context(self, ctx):
        return {
            'date_from': ctx.get('date_from'),
            'date_to': ctx.get('date_to'),
            'company_ids': ctx.get('company_ids') or [],
            'company_id': (ctx.get('company_ids') or [False])[0],
            'uid': self.env.uid,
            'user': self.env.user,
            'context_today': lambda: fields.Date.context_today(self),
            'datetime': safe_datetime,
            'relativedelta': safe_dateutil.relativedelta.relativedelta,
            'time': time,
        }

    def _get_env(self, ctx):
        env = self.env
        if self.as_superuser:
            env = env(su=True)
        companies = ctx.get('company_ids') or []
        if companies:
            env = env(context=dict(env.context, allowed_company_ids=companies))
        if self.context_expr:
            extra = safe_eval(self.context_expr, self._eval_context(ctx))
            if not isinstance(extra, dict):
                raise UserError(self.env._('The context of side "%s" must be a dictionary.', self.name))
            env = env(context=dict(env.context, **{k: (fields.Date.to_string(v) if isinstance(v, date) else v)
                                                   for k, v in extra.items()}))
        return env

    def _date_mode(self, ctx):
        mode = self.date_mode if self.date_mode != 'inherit' else ctx.get('period_mode', 'period')
        return mode or 'none'

    def _model_domain(self, ctx, Model):
        domain = Domain(safe_eval(self.domain or '[]', self._eval_context(ctx)))
        mode = self._date_mode(ctx)
        if self.date_path and mode != 'none':
            fname = self.date_path.split('.')[0].split(':')[0]
            field = Model._fields.get(fname)
            if not field:
                raise UserError(self.env._('The date field "%(f)s" does not exist on %(m)s.', f=fname, m=Model._name))
            lower, upper = ctx.get('date_from'), ctx.get('date_to')
            if field.type == 'datetime':
                lower, upper = self._datetime_bounds(lower, upper)
                if upper:
                    domain &= Domain(self.date_path, '<', upper)
            elif upper:
                domain &= Domain(self.date_path, '<=', upper)
            if mode == 'period' and lower:
                domain &= Domain(self.date_path, '>=', lower)
        if self.company_path and ctx.get('company_ids'):
            fname = self.company_path.split('.')[0]
            if fname in Model._fields:
                domain &= Domain(self.company_path, 'in', ctx['company_ids'])
        if self.is_move_line:
            domain &= self._move_line_domain()
        return domain

    def _move_line_domain(self):
        domain = Domain.TRUE
        if self.account_ids:
            domain &= Domain('account_id', 'in', self.account_ids.ids)
        codes = [c.strip() for c in (self.account_codes or '').split(',') if c.strip()]
        if codes:
            domain &= Domain.OR([Domain('account_id.code', '=like', c + '%') for c in codes])
        types = [t.strip() for t in (self.account_type_filter or '').split(',') if t.strip()]
        if types:
            domain &= Domain('account_id.account_type', 'in', types)
        if self.journal_ids:
            domain &= Domain('journal_id', 'in', self.journal_ids.ids)
        if self.posted_only:
            domain &= Domain('parent_state', '=', 'posted')
        return domain

    def _datetime_bounds(self, lower, upper):
        tz = pytz.timezone(self.env.user.tz or self.env.context.get('tz') or 'UTC')

        def to_utc(d):
            local = tz.localize(datetime.combine(d, time.min))
            return local.astimezone(pytz.utc).replace(tzinfo=None)
        return (to_utc(lower) if lower else None), (to_utc(upper + timedelta(days=1)) if upper else None)

    # ------------------------------------------------------------------
    # Fetching
    # ------------------------------------------------------------------
    def _fetch(self, ctx):
        """Return the rows of this source.

        Each row is a dict: keys (raw values per key part), labels, values ({measure_id: float}), date,
        reference, description, company_id, drill (how to open the records), count.
        In transaction matching each row is one record; otherwise rows may already be grouped.
        """
        self.ensure_one()
        if self.source_type == 'model':
            return self._fetch_model(ctx)
        if self.source_type == 'file':
            return self._rows_from_dicts(self._file_dicts(ctx), ctx, 'file')
        if self.source_type == 'sql':
            return self._rows_from_dicts(self._sql_dicts(ctx), ctx, 'sql')
        if self.source_type == 'remote':
            return self._rows_from_dicts(self._remote_dicts(ctx), ctx, 'remote')
        if self.source_type == 'report':
            return self._rows_from_dicts(self._report_dicts(ctx), ctx, 'report')
        return []

    def _key_lines(self, ctx):
        by_key = {k.key_id.id: k for k in self.key_ids}
        return [by_key.get(key.id) for key in ctx['keys']]

    def _measure_lines(self, ctx):
        by_measure = {m.measure_id.id: m for m in self.measure_ids}
        return [(measure, by_measure.get(measure.id)) for measure in ctx['measures']]

    def _needs_records(self, Model, ctx):
        if self.compute_mode == 'records' or ctx.get('mode') == 'match':
            return True
        if self.compute_mode == 'group':
            return False
        paths = [k.path for k in self._key_lines(ctx) if k and k.path]
        for path in paths:
            field = Model._fields.get(path.split('.')[0].split(':')[0])
            if not field or not field.store or field.type not in GROUPABLE:
                return True
        for measure, line in self._measure_lines(ctx):
            if not line:
                continue
            if line.expression:
                return True
            if line.aggregator in ('count',) and not line.path:
                continue
            field = Model._fields.get((line.path or '').split('.')[0])
            if not field or '.' in (line.path or '') or not field.store or field.type not in NUMERIC + ('many2one', 'char', 'integer'):
                return True
            if line.aggregator not in ('count', 'count_distinct') and field.type not in NUMERIC:
                return True
        if self.date_path and ctx.get('date_grouping') not in (None, 'none'):
            field = Model._fields.get(self.date_path.split('.')[0])
            if not field or not field.store or '.' in self.date_path:
                return True
        if self.context_expr:
            return True
        return False

    def _fetch_model(self, ctx):
        if not self.model_id or self.model_id.model not in self.env:
            raise UserError(self.env._('Source "%s" has no model, or its app is not installed.', self.name))
        env = self._get_env(ctx)
        Model = env[self.model_id.model]
        domain = self._model_domain(ctx, Model)
        if self._needs_records(Model, ctx):
            return self._fetch_records(Model, domain, ctx)
        return self._fetch_grouped(Model, domain, ctx)

    def _fetch_grouped(self, Model, domain, ctx):
        key_lines = self._key_lines(ctx)
        groupby, slots = [], []
        for line in key_lines:
            if not line or not line.path:
                slots.append(None)
                continue
            head, rest = self._split_path(line.path)
            if head not in groupby:
                groupby.append(head)
            slots.append((groupby.index(head), rest))
        granularity = ctx.get('date_grouping')
        date_slot = None
        if self.date_path and granularity and granularity != 'none':
            # weeks start on different days depending on the language, so group by day and bucket in Python
            spec = '%s:%s' % (self.date_path, 'day' if granularity == 'week' else granularity)
            groupby.append(spec)
            date_slot = len(groupby) - 1
        company_slot = None
        if ctx.get('currency_id') and self.company_path and self.company_path in Model._fields:
            if self.company_path not in groupby:
                groupby.append(self.company_path)
            company_slot = groupby.index(self.company_path)
        aggregates, agg_map = [], []
        for measure, line in self._measure_lines(ctx):
            if not line:
                agg_map.append(None)
                continue
            if line.aggregator == 'count' or not line.path:
                spec = '__count'
            else:
                spec = '%s:%s' % (line.path, {'avg': 'avg', 'min': 'min', 'max': 'max',
                                              'count_distinct': 'count_distinct'}.get(line.aggregator, 'sum'))
            if spec not in aggregates:
                aggregates.append(spec)
            agg_map.append((aggregates.index(spec), line, measure))
        if '__count' not in aggregates:
            aggregates.append('__count')
        count_index = aggregates.index('__count')
        result = Model._read_group(domain, groupby, aggregates)
        rows = []
        for group in result:
            gvals, avals = group[:len(groupby)], group[len(groupby):]
            keys, labels = [], []
            for slot, line in zip(slots, key_lines):
                if slot is None:
                    keys.append(None)
                    labels.append('')
                    continue
                value, label = self._follow(gvals[slot[0]], slot[1], Model, groupby[slot[0]], line)
                keys.append(value)
                labels.append(label)
            values = {}
            for item in agg_map:
                if item is None:
                    continue
                idx, line, measure = item
                values[measure.id] = line._finish(avals[idx] or 0.0, None)
            drill = Domain(domain)
            for i, spec in enumerate(groupby):
                val = gvals[i]
                if ':' in spec:
                    fname, gran = spec.split(':')
                    if isinstance(val, (date, datetime)):
                        start = val.date() if isinstance(val, datetime) else val
                        end = start + {'day': relativedelta(days=1), 'week': relativedelta(weeks=1),
                                       'month': relativedelta(months=1), 'quarter': relativedelta(months=3),
                                       'year': relativedelta(years=1)}.get(gran, relativedelta(days=1))
                        if Model._fields[fname.split('.')[0]].type == 'datetime':
                            lo, hi = self._datetime_bounds(start, end - timedelta(days=1))
                            drill &= Domain(fname, '>=', lo) & Domain(fname, '<', hi)
                        else:
                            drill &= Domain(fname, '>=', start) & Domain(fname, '<', end)
                    continue
                if isinstance(val, models.BaseModel):
                    drill &= Domain(spec, '=', val.id if len(val) == 1 else False)
                else:
                    drill &= Domain(spec, '=', val)
            row = {
                'keys': keys, 'labels': labels, 'values': values,
                'date': gvals[date_slot] if date_slot is not None else None,
                'company_id': gvals[company_slot].id if company_slot is not None and gvals[company_slot] else None,
                'count': avals[count_index] or 0,
                'drill': {'model': Model._name, 'domain': list(drill), 'sudo': self.as_superuser},
            }
            rows.append(row)
        if granularity == 'week' and date_slot is not None:
            return self._aggregate(rows, ctx, granularity)
        return rows

    def _split_path(self, path):
        parts = path.split('.')
        return parts[0], parts[1:]

    def _follow(self, value, rest, Model, head, line):
        """Follow the remaining path from a grouped value, return (raw key, label)."""
        if ':' in head:
            label = bucket_label(value, head.split(':')[1])
            return label, label
        if head == 'id' and value:
            record = value if isinstance(value, models.BaseModel) else Model.browse(value)
            for seg in rest:
                record = record[seg] if len(record) <= 1 else record.mapped(seg)
            return self._value_and_label(record, line)
        field = Model._fields.get(head)
        if isinstance(value, models.BaseModel):
            record = value
            for seg in rest:
                if not record:
                    break
                record = record[seg] if len(record) <= 1 else record.mapped(seg)
            return self._value_and_label(record, line)
        if field is not None and field.type == 'selection' and not rest:
            selection = dict(field._description_selection(Model.env))
            return value, selection.get(value, value or '')
        return value, ('' if value in (None, False) else str(value))

    @staticmethod
    def _fallback_label(record):
        """Readable name for a record whose display name is empty, for example an order line without description."""
        parts = []
        for fname in ('order_id', 'move_id', 'picking_id', 'production_id', 'product_id', 'partner_id', 'name'):
            field = record._fields.get(fname)
            if not field:
                continue
            val = record[fname]
            text = val.display_name if isinstance(val, models.BaseModel) else val
            if text and text not in parts:
                parts.append(str(text))
            if len(parts) == 2:
                break
        return ' · '.join(parts) or '%s %s' % (record._description, record.id)

    def _value_and_label(self, value, line=None):
        if isinstance(value, models.BaseModel):
            if not value:
                return False, ''
            if len(value) == 1:
                label = value.display_name or self._fallback_label(value)
                code = value.code if 'code' in value._fields and value._fields['code'].type == 'char' else False
                if code and code not in (label or ''):
                    label = '%s %s' % (code, label)
                return '%s,%s' % (value._name, value.id), label
            ids = sorted(value.ids)
            return '%s,%s' % (value._name, '+'.join(map(str, ids))), ', '.join(r.display_name or self._fallback_label(r) for r in value)
        if value is None or value is False:
            return value, ''
        if isinstance(value, (date, datetime)):
            return fields.Date.to_string(value) if isinstance(value, date) and not isinstance(value, datetime) \
                else fields.Datetime.to_string(value), str(value)
        return value, str(value)

    def _get_path(self, record, path):
        value = record
        for seg in path.split('.'):
            if seg == 'id' and isinstance(value, models.BaseModel):
                continue
            seg = seg.split(':')[0]
            if isinstance(value, models.BaseModel):
                if not value:
                    return value
                value = value[seg] if len(value) == 1 else value.mapped(seg)
            else:
                return value
        return value

    def _fetch_records(self, Model, domain, ctx):
        key_lines = self._key_lines(ctx)
        measure_lines = self._measure_lines(ctx)
        ids = Model.search(domain, order='id', limit=self.record_limit or None).ids
        granularity = ctx.get('date_grouping')
        match = ctx.get('mode') == 'match'
        rows = []
        for start in range(0, len(ids), 1000):
            batch = Model.browse(ids[start:start + 1000])
            for rec in batch:
                keys, labels = [], []
                for line in key_lines:
                    if not line or not line.path:
                        keys.append(None)
                        labels.append('')
                        continue
                    raw = self._get_path(rec, line.path)
                    value, label = self._value_and_label(raw, line)
                    if line.expression:
                        value = line._eval(value, {'rec': rec})
                        label = str(value)
                    if ':' in line.path and isinstance(raw, (date, datetime)):
                        value = label = bucket_label(raw, line.path.split(':')[1])
                    keys.append(value)
                    labels.append(label)
                values = {}
                for measure, line in measure_lines:
                    if not line:
                        continue
                    raw = self._get_path(rec, line.path) if line.path else 1.0
                    if isinstance(raw, models.BaseModel):
                        raw = raw.ids
                    values[measure.id] = line._row_value(raw, {'rec': rec})
                rdate = self._get_path(rec, self.date_path) if self.date_path else None
                company = self._get_path(rec, self.company_path) if self.company_path else None
                row = {
                    'keys': keys, 'labels': labels, 'values': values,
                    'date': rdate if isinstance(rdate, (date, datetime)) else None,
                    'company_id': company.id if isinstance(company, models.BaseModel) and len(company) == 1 else None,
                    'count': 1,
                    'ids': [rec.id],
                    'reference': str(self._get_path(rec, self.reference_path) or '') if self.reference_path else '',
                    'description': str(self._value_and_label(self._get_path(rec, self.label_path))[1]) if self.label_path else rec.display_name,
                    'drill': {'model': Model._name, 'sudo': self.as_superuser},
                }
                rows.append(row)
            batch.invalidate_recordset()
        if match:
            return rows
        return self._aggregate(rows, ctx, granularity)

    def _aggregate(self, rows, ctx, granularity):
        """Group rows on keys (and period bucket) and total the measures."""
        measure_lines = dict((m.id, l) for m, l in self._measure_lines(ctx) if l)
        groups = {}
        for row in rows:
            bucket = bucket_label(row.get('date'), granularity) if granularity and granularity != 'none' else ''
            gkey = (tuple(str(k) for k in row['keys']), bucket, row.get('company_id'))
            grp = groups.get(gkey)
            if grp is None:
                grp = groups[gkey] = {
                    'keys': list(row['keys']), 'labels': list(row['labels']), 'values': defaultdict(float),
                    'date': row.get('date'), 'company_id': row.get('company_id'), 'count': 0,
                    'ids': [], 'file_rows': [], 'drill': row.get('drill'), '_distinct': defaultdict(set),
                    '_minmax': {}, '_avg': defaultdict(list),
                }
            grp['count'] += row.get('count', 1)
            for mid, val in row['values'].items():
                line = measure_lines.get(mid)
                agg = line.aggregator if line else 'sum'
                if agg == 'count_distinct':
                    grp['_distinct'][mid].update(val if isinstance(val, (list, tuple, set)) else [val])
                elif agg in ('min', 'max'):
                    cur = grp['_minmax'].get(mid)
                    grp['_minmax'][mid] = val if cur is None else (min(cur, val) if agg == 'min' else max(cur, val))
                elif agg == 'avg':
                    grp['_avg'][mid].append(val)
                else:
                    grp['values'][mid] += val or 0.0
            if row.get('ids') and len(grp['ids']) < DRILL_IDS_LIMIT:
                grp['ids'].extend(row['ids'])
            if row.get('file_rows') and len(grp['file_rows']) < DRILL_IDS_LIMIT:
                grp['file_rows'].extend(row['file_rows'])
            if not row.get('ids') and (row.get('drill') or {}).get('domain') is not None:
                grp.setdefault('_domains', []).append(row['drill']['domain'])
        out = []
        for grp in groups.values():
            for mid, vals in grp.pop('_distinct').items():
                grp['values'][mid] = float(len(vals))
            for mid, val in grp.pop('_minmax').items():
                grp['values'][mid] = val
            for mid, vals in grp.pop('_avg').items():
                grp['values'][mid] = sum(vals) / len(vals) if vals else 0.0
            for mid, line in measure_lines.items():
                if mid in grp['values'] or line.aggregator == 'count':
                    grp['values'][mid] = line._finish(grp['values'].get(mid, 0.0), None, already_factored=True)
            grp['values'] = dict(grp['values'])
            domains = grp.pop('_domains', None)
            if grp['ids'] and grp.get('drill'):
                grp['drill'] = dict(grp['drill'], domain=[('id', 'in', grp['ids'])])
            elif domains and grp.get('drill'):
                grp['drill'] = dict(grp['drill'], domain=list(Domain.OR([Domain(d) for d in domains[:200]])))
            out.append(grp)
        return out

    # ------------------------------------------------------------------
    # Dictionaries from files, SQL and other databases
    # ------------------------------------------------------------------
    def _rows_from_dicts(self, dicts, ctx, origin):
        key_lines = self._key_lines(ctx)
        measure_lines = self._measure_lines(ctx)
        mode = self._date_mode(ctx)
        lower, upper = ctx.get('date_from'), ctx.get('date_to')
        rows = []
        for number, data in dicts:
            variables = {}
            for col, val in data.items():
                if col == '__letters__':
                    continue
                if isinstance(val, str) and NUMBER_RE.match(val.strip()):
                    variables[col] = self._to_number(val)
                elif val == '':
                    variables[col] = None
                else:
                    variables[col] = val
            variables['row'] = data
            if self.row_filter:
                try:
                    if not safe_eval(self.row_filter, dict(variables, **self._eval_context(ctx))):
                        continue
                except Exception as exc:  # noqa: BLE001
                    raise UserError(self.env._('Row filter of "%(s)s" failed on row %(r)s: %(e)s', s=self.name, r=number, e=exc))
            rdate = None
            if self.date_path:
                rdate = self._to_date(self._column(data, self.date_path))
                if mode != 'none' and rdate:
                    if upper and rdate > upper:
                        continue
                    if mode == 'period' and lower and rdate < lower:
                        continue
            keys, labels = [], []
            for line in key_lines:
                if not line or not line.path:
                    keys.append(None)
                    labels.append('')
                    continue
                value = self._column(data, line.path)
                if line.expression:
                    value = line._eval(value, variables)
                if isinstance(value, float) and value.is_integer():
                    value = int(value)
                keys.append(value)
                labels.append('' if value in (None, False) else str(value))
            values = {}
            for measure, line in measure_lines:
                if not line:
                    continue
                raw = self._column(data, line.path) if line.path else 1.0
                values[measure.id] = line._row_value(self._to_number(raw) if line.aggregator not in ('count_distinct',) else raw, variables)
            rows.append({
                'keys': keys, 'labels': labels, 'values': values, 'date': rdate, 'company_id': None, 'count': 1,
                'file_rows': [number] if origin == 'file' else [],
                'reference': str(self._column(data, self.reference_path) or '') if self.reference_path else '',
                'description': str(self._column(data, self.label_path) or '') if self.label_path else '',
                'drill': {'origin': origin, 'source_id': self.id},
                'raw': data if ctx.get('mode') == 'match' else None,
            })
        if ctx.get('mode') == 'match':
            return rows
        return self._aggregate(rows, ctx, ctx.get('date_grouping'))

    def _column(self, data, path):
        if not path:
            return None
        if path in data:
            return data[path]
        ident = column_identifier(path)
        if ident in data:
            return data[ident]
        if re.fullmatch(r'[A-Za-z]{1,3}', path) and '__letters__' in data:
            return data['__letters__'].get(path.upper())
        if re.fullmatch(r'#\d+', path) and '__letters__' in data:
            return list(data['__letters__'].values())[int(path[1:]) - 1] if int(path[1:]) <= len(data['__letters__']) else None
        return None

    def _to_number(self, value):
        if value is None or value == '':
            return 0.0
        if isinstance(value, bool):
            return float(value)
        if isinstance(value, (int, float)):
            return float(value)
        text = str(value).strip()
        negative = text.startswith('(') and text.endswith(')')
        text = re.sub(r'[^\d,.\-]', '', text)
        if self.decimal_separator == ',':
            text = text.replace('.', '').replace(',', '.')
        else:
            text = text.replace(',', '')
        if text.endswith('-'):
            text = '-' + text[:-1]
        try:
            number = float(text)
        except ValueError:
            return 0.0
        return -abs(number) if negative else number

    def _to_date(self, value):
        if not value:
            return None
        if isinstance(value, datetime):
            return value.date()
        if isinstance(value, date):
            return value
        text = str(value).strip()
        formats = [self.date_format] if self.date_format else []
        formats += ['%Y-%m-%d', '%Y-%m-%d %H:%M:%S', '%d/%m/%Y', '%m/%d/%Y', '%d-%m-%Y', '%d.%m.%Y', '%Y/%m/%d', '%d %b %Y', '%b %d, %Y']
        candidates = [text, text[:10], text.split(' ')[0], text.split('T')[0]]
        for fmt in formats:
            for candidate in candidates:
                try:
                    return datetime.strptime(candidate, fmt).date()
                except ValueError:
                    continue
        return None

    def _read_file(self, limit=None):
        """Return (header, list of (row number, dict))."""
        if not self.file_data:
            raise UserError(self.env._('Upload a file for side "%s".', self.name))
        raw = binary_bytes(self.file_data)
        name = (self.file_name or '').lower()
        header_row = max(self.header_row or 1, 1)
        table = []
        if name.endswith(('.xlsx', '.xlsm')) or raw[:2] == b'PK':
            import openpyxl
            book = openpyxl.load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
            sheet = book[self.sheet_name] if self.sheet_name and self.sheet_name in book.sheetnames else book.worksheets[0]
            for i, values in enumerate(sheet.iter_rows(values_only=True), start=1):
                table.append((i, list(values)))
                if limit and i >= header_row + limit:
                    break
        elif name.endswith('.xls'):
            import xlrd
            book = xlrd.open_workbook(file_contents=raw)
            sheet = book.sheet_by_name(self.sheet_name) if self.sheet_name else book.sheet_by_index(0)
            for i in range(sheet.nrows):
                table.append((i + 1, sheet.row_values(i)))
        else:
            text = None
            for encoding in ('utf-8-sig', 'cp1252', 'latin-1'):
                try:
                    text = raw.decode(encoding)
                    break
                except UnicodeDecodeError:
                    continue
            delimiter = self.delimiter
            if not delimiter or delimiter == 'auto':
                try:
                    delimiter = csv.Sniffer().sniff(text[:5000], delimiters=',;\t|').delimiter
                except csv.Error:
                    delimiter = ','
            for i, values in enumerate(csv.reader(io.StringIO(text), delimiter=delimiter), start=1):
                table.append((i, values))
                if limit and i >= header_row + limit:
                    break
        header = []
        for number, values in table:
            if number == header_row:
                header = [str(v).strip() if v not in (None, '') else 'Column %d' % (j + 1) for j, v in enumerate(values)]
                break
        rows = []
        for number, values in table:
            if number <= header_row or not any(v not in (None, '') for v in values):
                continue
            data, letters = {}, {}
            for j, value in enumerate(values):
                title = header[j] if j < len(header) else 'Column %d' % (j + 1)
                data[title] = value
                data[column_identifier(title)] = value
                letters[self._letter(j)] = value
            data['__letters__'] = letters
            rows.append((number, data))
        return header, rows

    def _letter(self, index):
        name = ''
        index += 1
        while index:
            index, rem = divmod(index - 1, 26)
            name = chr(65 + rem) + name
        return name

    def _file_dicts(self, ctx):
        return self._read_file()[1]

    def _sql_dicts(self, ctx):
        if not (self.env.user.has_group('base.group_system') or self.env.su):
            raise AccessError(self.env._('Only administrators can use SQL queries.'))
        params = {
            'date_from': ctx.get('date_from'), 'date_to': ctx.get('date_to'),
            'company_ids': tuple(ctx.get('company_ids') or [0]),
        }
        # Run inside a savepoint that is always rolled back, so the query can never change data.
        self.env.flush_all()
        cr = self.env.cr

        class _Rollback(Exception):
            pass
        columns, result = [], []
        try:
            with cr.savepoint(flush=False):
                cr.execute("SET LOCAL statement_timeout = 120000")
                cr.execute(self.sql_query, params)
                columns = [d[0] for d in cr.description]
                result = cr.fetchall()
                raise _Rollback()
        except _Rollback:
            pass
        rows = []
        for i, values in enumerate(result, start=1):
            data = {}
            for col, val in zip(columns, values):
                data[col] = val
                data[column_identifier(col)] = val
            rows.append((i, data))
        return rows

    def _remote_dicts(self, ctx):
        import requests
        src = self.sudo()
        if not (src.remote_url and src.remote_db and src.remote_model):
            raise UserError(self.env._('Fill in the URL, database and model of side "%s".', self.name))
        names = set()
        for line in self.key_ids:
            if line.path:
                names.add(line.path.split('.')[0].split(':')[0])
        for line in self.measure_ids:
            if line.path:
                names.add(line.path.split('.')[0])
        for extra in (self.date_path, self.reference_path, self.label_path):
            if extra:
                names.add(extra.split('.')[0])
        domain = safe_eval(src.remote_domain or '[]', self._eval_context(ctx))
        mode = self._date_mode(ctx)
        if self.date_path and mode != 'none':
            if ctx.get('date_to'):
                domain.append((self.date_path, '<=', fields.Date.to_string(ctx['date_to'])))
            if mode == 'period' and ctx.get('date_from'):
                domain.append((self.date_path, '>=', fields.Date.to_string(ctx['date_from'])))
        base_url = src.remote_url.rstrip('/')
        records = None
        try:
            response = requests.post(
                '%s/json/2/%s/search_read' % (base_url, src.remote_model),
                headers={'Authorization': 'bearer %s' % src.remote_key, 'X-Odoo-Database': src.remote_db},
                json={'domain': domain, 'fields': sorted(names)}, timeout=120)
            if response.status_code == 200:
                records = response.json()
        except requests.RequestException as exc:
            _logger.info('JSON-2 call failed, trying XML-RPC: %s', exc)
        if records is None:
            import xmlrpc.client
            common = xmlrpc.client.ServerProxy('%s/xmlrpc/2/common' % base_url, allow_none=True)
            uid = common.authenticate(src.remote_db, src.remote_login, src.remote_key, {})
            if not uid:
                raise UserError(self.env._('Could not sign in to %s with these credentials.', base_url))
            obj = xmlrpc.client.ServerProxy('%s/xmlrpc/2/object' % base_url, allow_none=True)
            records, offset = [], 0
            while True:
                chunk = obj.execute_kw(src.remote_db, uid, src.remote_key, src.remote_model, 'search_read',
                                       [domain], {'fields': sorted(names), 'limit': 5000, 'offset': offset})
                records += chunk
                if len(chunk) < 5000:
                    break
                offset += 5000
        rows = []
        for i, rec in enumerate(records, start=1):
            data = {}
            for key, value in rec.items():
                if isinstance(value, list) and len(value) == 2 and isinstance(value[0], int):
                    data[key] = value[1]
                    data[key + ':id'] = value[0]
                else:
                    data[key] = value
            rows.append((i, data))
        return rows

    def _report_dicts(self, ctx):
        if not self.report_id:
            raise UserError(self.env._('Choose the report of side "%s".', self.name))
        report = self.report_id.with_context(allowed_company_ids=ctx.get('company_ids') or self.env.company.ids)
        if not hasattr(report, '_get_lines'):
            raise UserError(self.env._('Install the Accounting reports app to read reports.'))

        def attr(obj, key):
            return obj.get(key) if isinstance(obj, dict) else getattr(obj, key, None)
        mode = self._date_mode(ctx)
        date_to = ctx.get('date_to') or fields.Date.context_today(self)
        date_opt = {'date_to': fields.Date.to_string(date_to), 'filter': 'custom',
                    'mode': 'range' if mode == 'period' else 'single'}
        if mode == 'period' and ctx.get('date_from'):
            date_opt['date_from'] = fields.Date.to_string(ctx['date_from'])
        options = report.get_options({'date': date_opt, 'unfold_all': self.report_unfold,
                                      'all_entries': self.report_all_entries})
        if options.get('report_id') and options['report_id'] != report.id:
            # the report was rerouted to a variant (country version, section)
            report = report.browse(options['report_id'])
        codes = {c.strip().lower() for c in (self.report_line_codes or '').split(',') if c.strip()}
        rows = []
        for i, line in enumerate(report._get_lines(options), start=1):
            model, res_id = report._get_model_info_from_id(attr(line, 'id'))
            data = {'name': attr(line, 'name'), 'line': False, 'account': False, 'level': attr(line, 'level')}
            if model == 'account.report.line' and res_id:
                rline = self.env['account.report.line'].browse(res_id)
                data['line'] = (rline.code or rline.name or '')
                if codes and (rline.code or '').lower() not in codes:
                    continue
            elif codes:
                continue
            if model == 'account.account' and res_id:
                data['account'] = 'account.account,%s' % res_id
            for column in attr(line, 'columns') or []:
                label = attr(column, 'expression_label')
                if label and label not in data:
                    value = attr(column, 'no_format')
                    data[label] = value if isinstance(value, (int, float)) else 0.0
            rows.append((i, data))
        return rows

    # ------------------------------------------------------------------
    # Actions
    # ------------------------------------------------------------------
    def action_upload_and_run(self):
        self.ensure_one()
        if not self.file_data:
            raise UserError(self.env._('Choose a file first.'))
        return self.comparison_id.action_run()

    def action_preview(self):
        self.ensure_one()
        comparison = self.comparison_id
        ctx = comparison._run_context(comparison._default_period(), comparison.company_ids.ids or self.env.company.ids)
        try:
            rows = self._fetch(ctx)
        except Exception as exc:  # noqa: BLE001 - preview shows the error
            self.last_preview = '<div class="alert alert-danger">%s</div>' % html_escape(str(exc))
            return True
        keys = ctx['keys']
        measures = ctx['measures']
        head = ''.join('<th>%s</th>' % html_escape(k.name) for k in keys)
        head += ''.join('<th class="text-end">%s</th>' % html_escape(m.name) for m in measures)
        head += '<th class="text-end">%s</th>' % self.env._('Records')
        body = ''
        totals = defaultdict(float)
        for row in rows[:50]:
            body += '<tr>' + ''.join('<td>%s</td>' % html_escape(l or '') for l in row['labels'])
            for m in measures:
                body += '<td class="text-end">%s</td>' % ('{:,.%df}' % max(m.digits, 0)).format(row['values'].get(m.id, 0.0))
            body += '<td class="text-end">%s</td></tr>' % row.get('count', 1)
        for row in rows:
            for m in measures:
                totals[m.id] += row['values'].get(m.id, 0.0)
        foot = '<tr class="fw-bold"><td colspan="%d">%s</td>' % (max(len(keys), 1), self.env._('Total of %s rows', len(rows)))
        foot += ''.join('<td class="text-end">%s</td>' % ('{:,.%df}' % max(m.digits, 0)).format(totals[m.id]) for m in measures)
        foot += '<td></td></tr>'
        self.last_preview = (
            '<p>%s</p><table class="table table-sm table-striped o_recon_preview"><thead><tr>%s</tr></thead>'
            '<tbody>%s</tbody><tfoot>%s</tfoot></table>' % (
                html_escape(self.env._('Period %(f)s to %(t)s, first 50 rows.', f=ctx.get('date_from') or '...', t=ctx.get('date_to') or '...')),
                head, body, foot))
        return True

    def action_open_records(self):
        self.ensure_one()
        if self.source_type != 'model' or not self.model_id:
            raise UserError(self.env._('Only Odoo Records sides can be opened.'))
        comparison = self.comparison_id
        ctx = comparison._run_context(comparison._default_period(), comparison.company_ids.ids or self.env.company.ids)
        Model = self._get_env(ctx)[self.model_id.model]
        return {
            'type': 'ir.actions.act_window', 'name': self.name, 'res_model': self.model_id.model,
            'view_mode': 'list,form', 'domain': list(self._model_domain(ctx, Model)), 'target': 'current',
        }


class ReconSourceKey(models.Model):
    _name = 'recon.source.key'
    _description = 'Match Field of a Side'
    _order = 'sequence, id'

    source_id = fields.Many2one('recon.source', required=True, ondelete='cascade', index=True)
    comparison_id = fields.Many2one(related='source_id.comparison_id', store=True)
    sequence = fields.Integer(related='key_id.sequence', store=True)
    key_id = fields.Many2one('recon.key', required=True, ondelete='cascade',
                             domain="[('comparison_id', '=', comparison_id)]")
    source_type = fields.Selection(related='source_id.source_type', string='Source Type')
    model_name = fields.Char(related='source_id.model_name')
    path = fields.Char(string='Field or Column',
                       help='Field path (for example account_id.code or product_id.default_code) or column name. '
                            'Add :month, :quarter or :year after a date field to group by period.')
    expression = fields.Char(help='Optional Python expression to change the value, for example value[:4] or '
                                  'value.split("-")[0]. "value" is the field value.')

    def _eval(self, value, variables):
        try:
            return safe_eval(self.expression, dict(variables or {}, value=value))
        except Exception as exc:  # noqa: BLE001
            raise UserError(self.env._('Key expression "%(e)s" failed: %(err)s', e=self.expression, err=exc))


class ReconSourceMeasure(models.Model):
    _name = 'recon.source.measure'
    _description = 'Number of a Side'
    _order = 'sequence, id'

    source_id = fields.Many2one('recon.source', required=True, ondelete='cascade', index=True)
    comparison_id = fields.Many2one(related='source_id.comparison_id', store=True)
    sequence = fields.Integer(related='measure_id.sequence', store=True)
    measure_id = fields.Many2one('recon.measure', required=True, ondelete='cascade',
                                 domain="[('comparison_id', '=', comparison_id)]")
    source_type = fields.Selection(related='source_id.source_type', string='Source Type')
    model_name = fields.Char(related='source_id.model_name')
    path = fields.Char(string='Field or Column', help='Numeric field or column. Leave empty to count records.')
    aggregator = fields.Selection([
        ('sum', 'Sum'), ('count', 'Count'), ('count_distinct', 'Count Distinct'),
        ('avg', 'Average'), ('min', 'Minimum'), ('max', 'Maximum'),
    ], default='sum', required=True)
    factor = fields.Float(default=1.0, help='Multiply the value, for example -1 for credit balances or 0.01 for cents.')
    expression = fields.Char(help='Optional Python expression per record or row. "value" is the field value; record '
                                  'sources also have "rec", files and SQL have the columns, for example debit - credit.')
    constant = fields.Float(string='Expected Value', help='For an Expected value source: the value every key should have.')

    def _eval(self, value, variables):
        try:
            return safe_eval(self.expression, dict(variables or {}, value=value))
        except Exception as exc:  # noqa: BLE001
            raise UserError(self.env._('Measure expression "%(e)s" failed: %(err)s', e=self.expression, err=exc))

    def _row_value(self, raw, variables):
        if self.aggregator == 'count_distinct':
            return raw if isinstance(raw, (list, tuple, set)) else [raw]
        if self.aggregator == 'count' and not self.expression:
            return 1.0 * (self.factor or 1.0)
        value = raw
        if self.expression:
            value = self._eval(raw, variables)
        try:
            value = float(value or 0.0)
        except (TypeError, ValueError):
            value = 0.0
        return value * (self.factor if self.factor else 1.0)

    def _finish(self, value, _unused, already_factored=False):
        try:
            value = float(value or 0.0)
        except (TypeError, ValueError):
            value = 0.0
        if already_factored:
            return value
        return value * (self.factor if self.factor else 1.0)
