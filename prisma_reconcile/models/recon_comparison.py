import hashlib
import itertools
import json
import logging
import time as time_mod
from collections import defaultdict
from datetime import date, datetime, timedelta
from difflib import SequenceMatcher

from dateutil.relativedelta import relativedelta

from odoo import api, fields, models
from odoo.modules import module as odoo_module
from odoo.exceptions import UserError, ValidationError
from odoo.fields import Domain
from odoo.tools import float_round

from .recon_source import bucket_label

_logger = logging.getLogger(__name__)

PERIOD_PRESETS = [
    ('this_month', 'This Month'),
    ('last_month', 'Last Month'),
    ('this_quarter', 'This Quarter'),
    ('last_quarter', 'Last Quarter'),
    ('this_year', 'This Year'),
    ('last_year', 'Last Year'),
    ('this_fiscal_year', 'This Fiscal Year'),
    ('last_fiscal_year', 'Last Fiscal Year'),
    ('last_30_days', 'Last 30 Days'),
    ('today', 'Today'),
    ('all', 'All Dates'),
    ('custom', 'Custom'),
]

STATUS_ORDER = {'different': 4, 'only_base': 3, 'only_other': 2, 'matched': 0}


class ReconComparison(models.Model):
    _name = 'recon.comparison'
    _description = 'Reconciliation'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _order = 'sequence, name'

    name = fields.Char(required=True, tracking=True, translate=True)
    code = fields.Char(help='Short reference, for example STK-GL.')
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    color = fields.Integer()
    category_id = fields.Many2one('recon.category', tracking=True)
    description = fields.Html(help='What is compared, why the numbers should agree and how to read the result.')
    recipe_code = fields.Char(readonly=True, string='Template', help='Template this reconciliation was created from.')

    company_ids = fields.Many2many('res.company', string='Companies', default=lambda self: self.env.company,
                                   help='Leave empty to use the companies selected when running.')
    company_mode = fields.Selection([
        ('together', 'All Companies Together'),
        ('each', 'One Result per Company'),
    ], default='together', required=True, string='Multi-Company')
    currency_id = fields.Many2one('res.currency', string='Convert to Currency',
                                  help='Convert amounts of each company (and of files) to this currency at the end '
                                       'of the period. Leave empty to keep company currency amounts.')

    mode = fields.Selection([
        ('balance', 'Total per Group'),
        ('total', 'Grand Total Only'),
        ('match', 'Match Transactions'),
    ], default='balance', required=True, tracking=True,
        help='Total per Group: one line per account, partner, product... Grand Total Only: one number per side. '
             'Match Transactions: pair individual lines, for example bank lines with payments.')
    period_mode = fields.Selection([
        ('as_of', 'Balance at Period End'),
        ('period', 'Movements in the Period'),
        ('none', 'All Dates'),
    ], default='period', required=True, string='Dates',
        help='Sources can override this, for example a balance on one side and movements on the other.')
    period_preset = fields.Selection(PERIOD_PRESETS, default='last_month', required=True, string='Period')
    date_from = fields.Date(string='From')
    date_to = fields.Date(string='To')
    date_grouping = fields.Selection([
        ('none', 'No Split'),
        ('day', 'Day'),
        ('week', 'Week'),
        ('month', 'Month'),
        ('quarter', 'Quarter'),
        ('year', 'Year'),
    ], default='none', required=True, string='Split Lines by',
        help='Add the period to the key, so each month (for example) is compared separately.')

    source_ids = fields.One2many('recon.source', 'comparison_id', string='Sides', copy=True)
    key_ids = fields.One2many('recon.key', 'comparison_id', string='Match Fields', copy=True)
    measure_ids = fields.One2many('recon.measure', 'comparison_id', string='Numbers', copy=True)
    key_map_ids = fields.One2many('recon.key.map', 'comparison_id', string='Translate Values', copy=True)
    match_rule_ids = fields.One2many('recon.match.rule', 'comparison_id', string='Matching Rules', copy=True)
    explainer_ids = fields.One2many('recon.explainer', 'comparison_id', string='Automatic Checks', copy=True)
    source_count = fields.Integer(compute='_compute_counts')
    file_source_id = fields.Many2one('recon.source', compute='_compute_counts', string='File Source')

    ignore_zero = fields.Boolean(string='Hide Lines Where Everything is Zero', default=True)
    store_matched = fields.Boolean(string='Keep Matched Lines', default=True,
                                   help='Keep the lines that agree in the results. Turn off for very large comparisons.')
    line_limit = fields.Integer(string='Most Lines Kept', default=50000, help='Largest number of lines kept per check.')
    run_in_background = fields.Boolean(string='Check in the Background', help='Useful for very large data: the check is queued and done a minute later.')

    preparer_id = fields.Many2one('res.users', string='Preparer', default=lambda self: self.env.user, tracking=True)
    reviewer_ids = fields.Many2many('res.users', 'recon_comparison_reviewer_rel', string='Reviewers',
                                    help='Users who may approve runs. Leave empty to allow every reviewer.')
    require_review = fields.Boolean(default=True, help='Runs must be approved before they count as done.')
    segregate = fields.Boolean(string='Approver Must Be Someone Else', default=lambda self: self.env.company.recon_segregate)
    auto_certify = fields.Selection([
        ('never', 'Never'),
        ('clean', 'When Nothing Is Left to Explain'),
        ('threshold', 'When What Is Left Is Below a Threshold'),
        ('zero', 'When Every Value Is Zero'),
    ], default='never', required=True, string='Approve Automatically')
    auto_certify_amount = fields.Float(string='Threshold')
    recheck_approved = fields.Boolean(string='Re-check Approved Periods',
                                      help='Every day, compute the last approved periods again and warn when a '
                                           'number has changed after approval.')
    recheck_count = fields.Integer(string='Periods to Re-check', default=3)

    schedule = fields.Selection([
        ('manual', 'Manually'),
        ('daily', 'Daily'),
        ('weekly', 'Weekly'),
        ('monthly', 'Monthly'),
    ], default='manual', required=True, tracking=True)
    next_run = fields.Datetime()
    notify_user_ids = fields.Many2many('res.users', 'recon_comparison_notify_rel', string='Notify',
                                       help='Users told about the result of scheduled runs.')
    notify_on = fields.Selection([
        ('always', 'Always'),
        ('differences', 'When There Are Differences'),
        ('change', 'When the Result Changes'),
    ], default='differences', required=True)
    create_activity = fields.Boolean(default=True, help='Give the preparer a to-do when a run has differences.')

    adj_journal_id = fields.Many2one('account.journal', string='Adjustment Journal', default=lambda self: self.env.company.recon_adj_journal_id)
    adj_account_id = fields.Many2one('account.account', string='Account to Adjust')
    adj_counter_account_id = fields.Many2one('account.account', string='Counterpart Account')
    adj_sign = fields.Selection([('plus', 'Difference (B - A)'), ('minus', 'Opposite (A - B)')],
                                default='plus', string='Amount Booked')

    run_ids = fields.One2many('recon.run', 'comparison_id', string='Runs')
    run_count = fields.Integer(compute='_compute_counts')
    last_run_id = fields.Many2one('recon.run', compute='_compute_last_run', store=True)
    last_result = fields.Selection([
        ('never', 'Not Checked'), ('clean', 'Matching'), ('explained', 'Explained'),
        ('differences', 'Differences'), ('error', 'Error'),
    ], compute='_compute_last_run', store=True, default='never')
    last_difference = fields.Float(compute='_compute_last_run', store=True)
    last_unexplained = fields.Float(compute='_compute_last_run', store=True)
    last_run_date = fields.Datetime(compute='_compute_last_run', store=True)
    last_review_state = fields.Selection(related='last_run_id.review_state')
    primary_measure_id = fields.Many2one('recon.measure', compute='_compute_primary')

    @api.depends('source_ids', 'run_ids')
    def _compute_counts(self):
        for rec in self:
            rec.source_count = len(rec.source_ids)
            rec.run_count = len(rec.run_ids)
            rec.file_source_id = rec.source_ids.filtered(lambda s: s.source_type == 'file')[:1]

    @api.depends('run_ids.state', 'run_ids.result', 'run_ids.unexplained_difference')
    def _compute_last_run(self):
        for rec in self:
            runs = rec.run_ids.filtered(lambda r: r.state in ('done', 'error')).sorted(lambda r: (r.run_date or datetime.min, r.id), reverse=True)
            last = runs[:1]
            rec.last_run_id = last
            rec.last_result = 'error' if last.state == 'error' else (last.result or 'never') if last else 'never'
            rec.last_difference = last.total_abs_difference if last else 0.0
            rec.last_unexplained = last.unexplained_difference if last else 0.0
            rec.last_run_date = last.run_date if last else False

    @api.depends('measure_ids.is_primary')
    def _compute_primary(self):
        for rec in self:
            rec.primary_measure_id = rec.measure_ids.filtered('is_primary')[:1] or rec.measure_ids[:1]

    @api.constrains('source_ids', 'mode')
    def _check_sources(self):
        for rec in self:
            if rec.mode == 'match' and any(s.source_type == 'constant' for s in rec.source_ids):
                raise ValidationError(self.env._('Match Transactions cannot use a Fixed Value side.'))

    def _column_sources(self):
        self.ensure_one()
        return self.source_ids.filtered(lambda s: not s.merge_into_id).sorted(lambda s: (s.sequence, s.id))

    # ------------------------------------------------------------------
    # Periods
    # ------------------------------------------------------------------
    def _period_for(self, preset, ref=None):
        self.ensure_one()
        today = ref or fields.Date.context_today(self)
        if preset == 'custom':
            return self.date_from, self.date_to
        if preset == 'all':
            return None, today
        if preset == 'today':
            return today, today
        if preset == 'last_30_days':
            return today - timedelta(days=29), today
        if preset in ('this_month', 'last_month'):
            start = today.replace(day=1)
            if preset == 'last_month':
                start = start - relativedelta(months=1)
            return start, start + relativedelta(months=1, days=-1)
        if preset in ('this_quarter', 'last_quarter'):
            start = date(today.year, 3 * ((today.month - 1) // 3) + 1, 1)
            if preset == 'last_quarter':
                start = start - relativedelta(months=3)
            return start, start + relativedelta(months=3, days=-1)
        if preset in ('this_year', 'last_year'):
            year = today.year - (1 if preset == 'last_year' else 0)
            return date(year, 1, 1), date(year, 12, 31)
        if preset in ('this_fiscal_year', 'last_fiscal_year'):
            company = (self.company_ids[:1] or self.env.company)
            ref_date = today if preset == 'this_fiscal_year' else today - relativedelta(years=1)
            dates = company.compute_fiscalyear_dates(ref_date)
            return dates['date_from'], dates['date_to']
        return None, today

    def _default_period(self):
        return self._period_for(self.period_preset)

    def _run_context(self, period, company_ids):
        self.ensure_one()
        date_from, date_to = period
        if self.period_mode == 'as_of':
            pass
        return {
            'date_from': date_from,
            'date_to': date_to,
            'company_ids': list(company_ids or []),
            'period_mode': self.period_mode,
            'date_grouping': self.date_grouping if self.mode != 'total' else 'none',
            'keys': self.key_ids.sorted(lambda k: (k.sequence, k.id)) if self.mode != 'total' else self.env['recon.key'],
            'measures': self.measure_ids.sorted(lambda m: (m.sequence, m.id)),
            'mode': self.mode,
            'currency_id': self.currency_id.id,
        }

    # ------------------------------------------------------------------
    # Running
    # ------------------------------------------------------------------
    def action_run(self):
        """Run now on the default period."""
        runs = self.env['recon.run']
        for rec in self:
            runs |= rec._start_runs(*rec._default_period())
        if len(runs) == 1:
            return runs.action_open()
        return {'type': 'ir.actions.act_window', 'res_model': 'recon.run', 'view_mode': 'list,form',
                'domain': [('id', 'in', runs.ids)], 'name': self.env._('Results')}

    def action_run_wizard(self):
        return {
            'type': 'ir.actions.act_window', 'res_model': 'recon.run.wizard', 'view_mode': 'form', 'target': 'new',
            'context': {'default_comparison_ids': [(6, 0, self.ids)]}, 'name': self.env._('Check a Period'),
        }

    def _start_runs(self, date_from, date_to, company_ids=None, background=None, origin='manual'):
        self.ensure_one()
        if not self.source_ids:
            raise UserError(self.env._('Set up the sides of "%s" first.', self.name))
        if not self.measure_ids:
            raise UserError(self.env._('Add a Measure to "%s" first (Matching tab).', self.name))
        companies = self.env['res.company'].browse(company_ids) if company_ids else (self.company_ids or self.env.company)
        groups = [companies] if self.company_mode == 'together' else [c for c in companies]
        runs = self.env['recon.run']
        background = self.run_in_background if background is None else background
        for group in groups:
            run = self.env['recon.run'].create({
                'comparison_id': self.id, 'date_from': date_from, 'date_to': date_to,
                'company_ids': [(6, 0, group.ids)], 'state': 'queued' if background else 'draft', 'origin': origin,
            })
            runs |= run
            if not background:
                run._compute_results()
        if background:
            self.env.ref('prisma_reconcile.cron_process_queue')._trigger()
        return runs

    def _execute(self, date_from, date_to, company_ids):
        """Compute the comparison. Returns a dict with lines and summary, nothing is stored."""
        self.ensure_one()
        ctx = self._run_context((date_from, date_to), company_ids)
        sources = self._column_sources()
        fetched = {}
        timings = {}
        for src in self.source_ids.sorted(lambda s: (s.sequence, s.id)):
            if src.source_type == 'constant':
                continue
            started = time_mod.time()
            rows = src._fetch(ctx)
            target = src.merge_into_id if src.merge_into_id in sources else src
            for row in rows:
                row['_src'] = src
            fetched.setdefault(target.id, []).extend(rows)
            timings[src.name] = round(time_mod.time() - started, 2)
        if self.mode == 'match':
            result = self._match(sources, fetched, ctx)
        else:
            result = self._compare(sources, fetched, ctx)
        result['timings'] = timings
        return result

    def _normalize_key(self, src, row, ctx, mappings):
        parts = []
        for i, key in enumerate(ctx['keys']):
            raw = row['keys'][i] if i < len(row['keys']) else None
            text = key.normalize(raw)
            mapped = mappings.get((src.id, key.id, text)) or mappings.get((False, key.id, text))
            if mapped is not None:
                text = mapped
            parts.append(text)
        if ctx['date_grouping'] and ctx['date_grouping'] != 'none':
            parts.append(bucket_label(row.get('date'), ctx['date_grouping']))
        return tuple(parts)

    def _mappings(self):
        mappings = {}
        for m in self.key_map_ids:
            mappings[(m.source_id.id or False, m.key_id.id, m.key_id.normalize(m.from_value))] = m.key_id.normalize(m.to_value)
        return mappings

    def _currency_rates(self, ctx):
        """Factor to convert each company's currency into the comparison currency."""
        if not self.currency_id:
            return {}
        rates = {}
        target = self.currency_id
        day = ctx.get('date_to') or fields.Date.context_today(self)
        for company in self.env['res.company'].browse(ctx['company_ids'] or self.env.company.ids):
            rates[company.id] = company.currency_id._convert(1.0, target, company, day, round=False)
        return rates

    def _convert_row(self, src, row, ctx, rates):
        if not rates:
            return row['values']
        factor = None
        if src.source_type == 'file' and src.file_currency_id and src.file_currency_id != self.currency_id:
            company = self.env['res.company'].browse((ctx['company_ids'] or self.env.company.ids)[0])
            factor = src.file_currency_id._convert(1.0, self.currency_id, company, ctx.get('date_to') or fields.Date.context_today(self), round=False)
        elif row.get('company_id') in rates:
            factor = rates[row['company_id']]
        if factor is None or factor == 1.0:
            return row['values']
        values = dict(row['values'])
        for measure in ctx['measures']:
            if measure.kind == 'amount' and measure.id in values:
                values[measure.id] = values[measure.id] * factor
        return values

    def _compare(self, sources, fetched, ctx):
        measures = ctx['measures']
        mappings = self._mappings()
        rates = self._currency_rates(ctx)
        base = sources[:1]
        table = {}
        order = []
        for src in sources:
            for row in fetched.get(src.id, []):
                origin = row.get('_src') or src
                ktuple = self._normalize_key(origin, row, ctx, mappings) if ctx['mode'] != 'total' else ()
                entry = table.get(ktuple)
                if entry is None:
                    entry = table[ktuple] = {'labels': None, 'label_src': None, 'src': {}}
                    order.append(ktuple)
                labels = list(row.get('labels') or [])
                if ctx['date_grouping'] and ctx['date_grouping'] != 'none' and ctx['mode'] != 'total':
                    labels.append(ktuple[-1])
                if entry['labels'] is None or (src == base and entry['label_src'] != base.id):
                    if any(labels) or entry['labels'] is None:
                        entry['labels'] = labels
                        entry['label_src'] = src.id
                sdata = entry['src'].setdefault(src.id, {'values': defaultdict(float), 'count': 0, 'drills': []})
                for mid, val in self._convert_row(origin, row, ctx, rates).items():
                    sdata['values'][mid] += val or 0.0
                sdata['count'] += row.get('count', 1)
                drill = row.get('drill')
                if drill and len(sdata['drills']) < 30:
                    sdata['drills'].append(dict(drill, file_rows=row.get('file_rows') or [], ids=row.get('ids') or []))
        constants = sources.filtered(lambda s: s.source_type == 'constant')
        if ctx['mode'] == 'total' and () not in table:
            table[()] = {'labels': [], 'label_src': None, 'src': {}}
            order.append(())
        for src in constants:
            consts = {m.measure_id.id: m.constant for m in src.measure_ids}
            for ktuple in order:
                table[ktuple]['src'][src.id] = {'values': dict(consts), 'count': 0, 'drills': [], 'constant': True}
        lines = []
        summary = defaultdict(float)
        counts = defaultdict(int)
        for ktuple in order:
            entry = table[ktuple]
            line = self._build_line(ktuple, entry, sources, measures)
            if line is None:
                continue
            for (mid, sid), val in line['totals'].items():
                summary[(mid, sid)] += val
            counts[line['status']] += 1
            lines.append(line)
        lines.sort(key=lambda l: (-STATUS_ORDER.get(l['status'], 0), -abs(l['difference']), l['label']))
        return {'lines': lines, 'summary': dict(summary), 'counts': dict(counts)}

    def _build_line(self, ktuple, entry, sources, measures):
        base = sources[:1]
        primary = self.primary_measure_id or measures[:1]
        values = []
        totals = {}
        all_zero = True
        statuses = []
        present = {sid for sid, d in entry['src'].items() if not d.get('constant')}
        for measure in measures:
            digits = max(measure.digits, 0)
            bval = float_round(entry['src'].get(base.id, {}).get('values', {}).get(measure.id, 0.0), precision_digits=digits)
            for src in sources:
                sdata = entry['src'].get(src.id)
                val = float_round(sdata['values'].get(measure.id, 0.0), precision_digits=digits) if sdata else 0.0
                totals[(measure.id, src.id)] = val
                if abs(val) >= 0.5 * 10 ** -digits:
                    all_zero = False
                diff = val - bval if src != base else 0.0
                ok = measure.within_tolerance(bval, diff) if src != base else True
                values.append({'measure_id': measure.id, 'source_id': src.id, 'value': val,
                               'difference': diff, 'matched': ok})
                if src == base:
                    continue
                if not ok:
                    if base.id not in present and src.id in present:
                        statuses.append('only_other')
                    elif src.id not in present and base.id in present and src.source_type != 'constant':
                        statuses.append('only_base')
                    else:
                        statuses.append('different')
        if all_zero and self.ignore_zero and self.mode != 'total':
            return None
        status = max(statuses, key=lambda s: STATUS_ORDER[s]) if statuses else 'matched'
        other = sources[1:2]
        p_base = totals.get((primary.id, base.id), 0.0)
        p_other = totals.get((primary.id, other.id), 0.0) if other else 0.0
        p_diffs = [v['difference'] for v in values if v['measure_id'] == primary.id and v['source_id'] != base.id]
        labels = entry['labels'] or []
        label = ' / '.join(l for l in labels if l) or (self.env._('Total') if not ktuple else ' / '.join(ktuple) or self.env._('(empty)'))
        drills = {str(sid): d['drills'] for sid, d in entry['src'].items() if d.get('drills')}
        counts = {str(sid): d.get('count', 0) for sid, d in entry['src'].items()}
        return {
            'key': ktuple, 'label': label, 'labels': labels, 'status': status, 'values': values, 'totals': totals,
            'base_value': p_base, 'other_value': p_other, 'difference': p_other - p_base if other else 0.0,
            'max_difference': max([abs(d) for d in p_diffs] or [0.0]), 'drills': drills, 'counts': counts,
        }

    # ------------------------------------------------------------------
    # Transaction matching
    # ------------------------------------------------------------------
    def _match(self, sources, fetched, ctx):
        primary = self.primary_measure_id or ctx['measures'][:1]
        mappings = self._mappings()
        base = sources[:1]
        rules = self.match_rule_ids.filtered('active').sorted(lambda r: (r.sequence, r.id))
        if not rules:
            rules = self.env['recon.match.rule'].new({'name': self.env._('Same key and amount'), 'use_key': True,
                                                      'group_mode': 'one_one', 'date_window': -1})
        digits = max(primary.digits, 0)

        def prep(src):
            items = []
            for i, row in enumerate(fetched.get(src.id, [])):
                items.append({
                    'i': i, 'src': src, 'row': row, 'key': self._normalize_key(row.get('_src') or src, row, ctx, mappings),
                    'amount': float_round(row['values'].get(primary.id, 0.0), precision_digits=digits),
                    'date': row.get('date').date() if isinstance(row.get('date'), datetime) else row.get('date'),
                    'ref': (row.get('reference') or '').strip().lower(),
                })
            return items

        base_items = prep(base)
        lines = []
        counts = defaultdict(int)
        summary = defaultdict(float)
        for item in base_items:
            summary[(primary.id, base.id)] += item['amount']
        for other in sources[1:]:
            other_items = prep(other)
            for item in other_items:
                summary[(primary.id, other.id)] += item['amount']
            free_b = {it['i']: it for it in base_items}
            free_o = {it['i']: it for it in other_items}
            for rule in rules:
                pairs = self._apply_rule(rule, free_b, free_o, primary)
                for b_list, o_list in pairs:
                    for it in b_list:
                        free_b.pop(it['i'], None)
                    for it in o_list:
                        free_o.pop(it['i'], None)
                    lines.append(self._match_line(b_list, o_list, other, rule, 'matched'))
            for it in free_b.values():
                lines.append(self._match_line([it], [], other, None, 'only_base'))
            for it in free_o.values():
                lines.append(self._match_line([], [it], other, None, 'only_other'))
        for line in lines:
            counts[line['status']] += 1
        lines.sort(key=lambda l: (-STATUS_ORDER.get(l['status'], 0), -abs(l['difference']), l['label']))
        return {'lines': lines, 'summary': dict(summary), 'counts': dict(counts)}

    def _rule_accepts(self, rule, b, o, amount_b=None, amount_o=None):
        if rule.use_key and b['key'] != o['key']:
            return False
        if rule.date_window is not None and rule.date_window >= 0 and b['date'] and o['date']:
            if abs((b['date'] - o['date']).days) > rule.date_window:
                return False
        if rule.reference_mode != 'none':
            rb, ro = b['ref'], o['ref']
            if not rb or not ro:
                return False
            if rule.reference_mode == 'equal' and rb != ro:
                return False
            if rule.reference_mode == 'contains' and rb not in ro and ro not in rb:
                return False
            if rule.reference_mode == 'similar' and SequenceMatcher(None, rb, ro).ratio() * 100 < (rule.similarity or 80):
                return False
        return True

    def _apply_rule(self, rule, free_b, free_o, primary):
        pairs = []
        tol = max(rule.amount_tolerance or 0.0, 0.5 * 10 ** -max(primary.digits, 0))
        index = defaultdict(list)
        for it in free_o.values():
            index[it['key'] if rule.use_key else ()].append(it)
        if rule.group_mode == 'one_one':
            used = set()
            for b in sorted(free_b.values(), key=lambda x: (x['date'] or date.min, x['i'])):
                best, best_score = None, None
                for o in index[b['key'] if rule.use_key else ()]:
                    if o['i'] in used or abs(o['amount'] - b['amount']) > tol:
                        continue
                    if not self._rule_accepts(rule, b, o):
                        continue
                    score = (abs(o['amount'] - b['amount']),
                             abs((b['date'] - o['date']).days) if b['date'] and o['date'] else 0)
                    if best_score is None or score < best_score:
                        best, best_score = o, score
                if best:
                    used.add(best['i'])
                    pairs.append(([b], [best]))
            return pairs
        size = max(min(rule.max_group or 3, 6), 2)
        if rule.group_mode == 'many_one':
            singles, pool_index = free_b, index
        else:
            singles = free_o
            pool_index = defaultdict(list)
            for it in free_b.values():
                pool_index[it['key'] if rule.use_key else ()].append(it)
        used = set()
        for one in sorted(singles.values(), key=lambda x: (x['date'] or date.min, x['i'])):
            pool = [p for p in pool_index[one['key'] if rule.use_key else ()]
                    if p['i'] not in used and (self._rule_accepts(rule, one, p) if rule.group_mode == 'many_one'
                                               else self._rule_accepts(rule, p, one))]
            pool = sorted(pool, key=lambda p: abs((one['date'] - p['date']).days) if one['date'] and p['date'] else 0)[:20]
            found = None
            for n in range(2, size + 1):
                for combo in itertools.combinations(pool, n):
                    if abs(sum(c['amount'] for c in combo) - one['amount']) <= tol:
                        found = combo
                        break
                if found:
                    break
            if found:
                for c in found:
                    used.add(c['i'])
                if rule.group_mode == 'many_one':
                    pairs.append(([one], list(found)))
                else:
                    pairs.append((list(found), [one]))
        return pairs

    def _match_line(self, b_list, o_list, other, rule, status):
        base_total = sum(i['amount'] for i in b_list)
        other_total = sum(i['amount'] for i in o_list)
        first = (b_list or o_list)[0]
        labels = list(first['row'].get('labels') or [])
        desc = first['row'].get('description') or first['row'].get('reference') or ''
        label = ' / '.join(l for l in labels if l)
        label = (label + ' - ' + desc) if label and desc else (label or desc or self.env._('(no key)'))
        rows = []
        for it in b_list + o_list:
            row = it['row']
            rows.append({
                'source_id': it['src'].id, 'description': (row.get('description') or '')[:250],
                'reference': (row.get('reference') or '')[:250], 'date': it['date'], 'amount': it['amount'],
                'res_model': (row.get('drill') or {}).get('model'), 'res_id': (row.get('ids') or [False])[0],
                'file_row': (row.get('file_rows') or [0])[0],
                'key_label': ' / '.join(l for l in (row.get('labels') or []) if l),
            })
        primary = self.primary_measure_id or self.measure_ids[:1]
        base = self._column_sources()[:1]
        return {
            'key': first['key'], 'label': label, 'labels': labels, 'status': status,
            'values': [
                {'measure_id': primary.id, 'source_id': base.id, 'value': base_total, 'difference': 0.0, 'matched': True},
                {'measure_id': primary.id, 'source_id': other.id, 'value': other_total,
                 'difference': other_total - base_total, 'matched': status == 'matched'},
            ],
            'totals': {}, 'base_value': base_total, 'other_value': other_total,
            'difference': other_total - base_total, 'max_difference': abs(other_total - base_total),
            'drills': {}, 'counts': {str(base.id): len(b_list), str(other.id): len(o_list)},
            'rows': rows, 'rule': rule.name if rule else '', 'other_source_id': other.id,
        }

    # ------------------------------------------------------------------
    # Explainers
    # ------------------------------------------------------------------
    def _explain(self, run, line_records):
        """Look for the usual causes and attach findings to lines (or to the run)."""
        self.ensure_one()
        ctx = self._run_context((run.date_from, run.date_to), run.company_ids.ids)
        Finding = self.env['recon.run.finding']
        primary = self.primary_measure_id or self.measure_ids[:1]
        open_lines = line_records.filtered(lambda l: l.status != 'matched')
        by_key = defaultdict(list)
        for line in open_lines:
            by_key[line.key_text].append(line)
        for explainer in self.explainer_ids.filtered('active'):
            if not explainer.model_name or explainer.model_name not in self.env:
                continue
            Model = self.env[explainer.model_name].with_context(allowed_company_ids=run.company_ids.ids or self.env.company.ids)
            src_stub = self.env['recon.source'].new({'domain': explainer.domain, 'date_path': explainer.date_path,
                                                    'date_mode': explainer.period_filter if explainer.period_filter != 'none' else 'none',
                                                    'company_path': explainer.company_path})
            try:
                domain = src_stub._model_domain(ctx, Model)
                records = Model.search(domain, limit=20000)
            except Exception as exc:  # noqa: BLE001 - an explainer must never stop a run
                _logger.warning('Explainer %s failed: %s', explainer.name, exc)
                Finding.create({'run_id': run.id, 'explainer_id': explainer.id, 'reason_id': explainer.reason_id.id,
                                'note': self.env._('Could not check: %s', exc)})
                continue
            if not records:
                continue
            paths = [p.strip() for p in (explainer.key_paths or '').split(',') if p.strip()]
            groups = defaultdict(lambda: {'ids': [], 'amount': 0.0})
            for rec in records:
                if paths:
                    parts = []
                    for i, key in enumerate(ctx['keys']):
                        raw = src_stub._get_path(rec, paths[i]) if i < len(paths) else None
                        value, _label = src_stub._value_and_label(raw)
                        parts.append(key.normalize(value))
                    if ctx['date_grouping'] and ctx['date_grouping'] != 'none':
                        parts.append(bucket_label(src_stub._get_path(rec, explainer.date_path) if explainer.date_path else None,
                                                  ctx['date_grouping']))
                    gkey = '\x1f'.join(parts)
                else:
                    gkey = None
                amount = 0.0
                if explainer.amount_path:
                    raw = src_stub._get_path(rec, explainer.amount_path)
                    try:
                        amount = float(raw or 0.0) * (explainer.factor or 1.0)
                    except (TypeError, ValueError):
                        amount = 0.0
                groups[gkey]['ids'].append(rec.id)
                groups[gkey]['amount'] += amount
            for gkey, data in groups.items():
                targets = by_key.get(gkey, []) if gkey is not None else [None]
                for line in targets:
                    vals = {
                        'run_id': run.id, 'line_id': line.id if line else False, 'explainer_id': explainer.id,
                        'reason_id': explainer.reason_id.id, 'count': len(data['ids']), 'amount': data['amount'],
                        'res_model': explainer.model_name, 'res_ids': data['ids'][:5000],
                    }
                    tol = max(primary.tolerance_abs or 0.0, 0.5 * 10 ** -max(primary.digits, 0))
                    if line and explainer.explainer_amount_ok(line, data['amount'], tol) and explainer.auto_explain \
                            and line.resolution == 'open':
                        vals['explains'] = True
                        line.with_context(recon_system=True).write({
                            'reason_id': explainer.reason_id.id, 'resolution': 'explained',
                            'note': (line.note or '') + self.env._('Explained automatically by "%s".', explainer.name),
                        })
                    Finding.create(vals)
        # Several explainers together may explain a line (for example moves in and moves out)
        tol = max(primary.tolerance_abs or 0.0, 0.5 * 10 ** -max(primary.digits, 0))
        for line in open_lines.filtered(lambda l: l.resolution == 'open'):
            findings = line.finding_ids.filtered(lambda f: f.explainer_id.amount_path and f.explainer_id.auto_explain)
            if len(findings) < 2:
                continue
            total = sum(findings.mapped('amount'))
            diff = line.difference
            if abs(abs(total) - abs(diff)) <= tol and abs(diff) > tol:
                main = max(findings, key=lambda f: abs(f.amount))
                findings.write({'explains': True})
                line.with_context(recon_system=True).write({
                    'reason_id': main.reason_id.id, 'resolution': 'explained',
                    'note': (line.note or '') + self.env._('Explained automatically by %s findings together.', len(findings)),
                })

    # ------------------------------------------------------------------
    # Scheduling and alerts
    # ------------------------------------------------------------------
    def _compute_next_run(self, after=None):
        after = after or fields.Datetime.now()
        for rec in self:
            if rec.schedule == 'daily':
                rec.next_run = after + timedelta(days=1)
            elif rec.schedule == 'weekly':
                rec.next_run = after + timedelta(weeks=1)
            elif rec.schedule == 'monthly':
                rec.next_run = after + relativedelta(months=1)
            else:
                rec.next_run = False

    @api.onchange('schedule')
    def _onchange_schedule(self):
        if self.schedule != 'manual' and not self.next_run:
            self.next_run = fields.Datetime.now()

    @api.model
    def _cron_scheduled(self):
        now = fields.Datetime.now()
        for rec in self.search([('schedule', '!=', 'manual'), ('next_run', '<=', now)]):
            try:
                with self.env.cr.savepoint():
                    rec._start_runs(*rec._default_period(), background=False, origin='schedule')
            except Exception as exc:  # noqa: BLE001
                _logger.exception('Scheduled reconciliation %s failed', rec.name)
                rec.message_post(body=self.env._('Scheduled check failed: %s', exc))
            rec._compute_next_run(now)
            if not odoo_module.current_test:
                self.env.cr.commit()
        for rec in self.search([('recheck_approved', '=', True)]):
            rec._recheck_approved()

    def _recheck_approved(self):
        self.ensure_one()
        runs = self.run_ids.filtered(lambda r: r.review_state in ('approved', 'auto') and not r.changed_after_approval)
        for run in runs.sorted(lambda r: r.date_to or date.min, reverse=True)[:max(self.recheck_count, 1)]:
            try:
                result = self._execute(run.date_from, run.date_to, run.company_ids.ids)
            except Exception as exc:  # noqa: BLE001
                _logger.warning('Re-check of %s failed: %s', run.name, exc)
                continue
            if run._fingerprint_of(result) != run.fingerprint:
                run._flag_changed(self.env._('Daily re-check'))

    def _notify(self, run, previous=None):
        self.ensure_one()
        has_diff = run.result == 'differences'
        primary = self.primary_measure_id
        if primary and primary.alert_threshold and run.unexplained_difference <= primary.alert_threshold:
            has_diff = False
        send = (self.notify_on == 'always' or (self.notify_on == 'differences' and has_diff)
                or (self.notify_on == 'change' and previous and previous.fingerprint != run.fingerprint))
        summary = self.env._('Explain the differences of %s', run.name)
        if has_diff and self.create_activity and self.preparer_id and not run.activity_ids.filtered(
                lambda a: a.summary == summary and a.user_id == self.preparer_id):
            run.activity_schedule('mail.mail_activity_data_todo', user_id=self.preparer_id.id, summary=summary)
        if send and self.notify_user_ids and run.origin == 'schedule':
            run.message_post(
                body=self.env._('%(name)s: %(result)s. Unexplained difference %(amount)s.', name=self.name,
                                result=dict(run._fields['result'].selection).get(run.result),
                                amount='{:,.2f}'.format(run.unexplained_difference)),
                partner_ids=self.notify_user_ids.partner_id.ids, subtype_xmlid='mail.mt_comment')

    # ------------------------------------------------------------------
    # Other actions
    # ------------------------------------------------------------------
    def action_upload_file(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_window', 'res_model': 'recon.source', 'res_id': self.file_source_id.id,
                'view_mode': 'form', 'target': 'new', 'name': self.env._('Upload File: %s', self.file_source_id.name),
                'views': [(self.env.ref('prisma_reconcile.view_recon_source_upload_form').id, 'form')]}

    def action_open_runs(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_window', 'res_model': 'recon.run', 'view_mode': 'list,form,graph,pivot',
                'domain': [('comparison_id', '=', self.id)], 'name': self.env._('Results: %s', self.name),
                'context': {'default_comparison_id': self.id}}

    def action_open_last(self):
        self.ensure_one()
        if not self.last_run_id:
            return self.action_run()
        return self.last_run_id.action_open()

    def action_export_json(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_url', 'url': '/recon/comparison/%s/json' % self.id, 'target': 'self'}

    def _export_dict(self):
        self.ensure_one()

        def model_of(rec):
            return rec.model_id.model if rec.model_id else False
        data = {
            'format': 'prisma_reconcile/1', 'name': self.name, 'code': self.code, 'mode': self.mode,
            'period_mode': self.period_mode, 'period_preset': self.period_preset, 'date_grouping': self.date_grouping,
            'company_mode': self.company_mode, 'ignore_zero': self.ignore_zero, 'description': self.description or '',
            'category': self.category_id.name or '', 'auto_certify': self.auto_certify,
            'auto_certify_amount': self.auto_certify_amount, 'require_review': self.require_review,
            'keys': [{k: key[k] for k in ('name', 'sequence', 'ignore_case', 'trim', 'remove_spaces', 'remove_punctuation',
                                          'strip_zeros', 'regex')} for key in self.key_ids],
            'measures': [{k: m[k] for k in ('name', 'code', 'sequence', 'kind', 'digits', 'tolerance_abs', 'tolerance_pct',
                                            'is_primary', 'alert_threshold')} for m in self.measure_ids],
            'sources': [],
            'maps': [{'source': m.source_id.name or False, 'key': m.key_id.name, 'from': m.from_value, 'to': m.to_value}
                     for m in self.key_map_ids],
            'rules': [{k: r[k] for k in ('name', 'sequence', 'use_key', 'reference_mode', 'similarity', 'amount_tolerance',
                                         'date_window', 'group_mode', 'max_group')} for r in self.match_rule_ids],
            'explainers': [{'name': e.name, 'reason': e.reason_id.name, 'model': model_of(e), 'domain': e.domain,
                            'date_path': e.date_path, 'period_filter': e.period_filter, 'company_path': e.company_path,
                            'key_paths': e.key_paths, 'amount_path': e.amount_path, 'factor': e.factor,
                            'auto_explain': e.auto_explain, 'help_text': e.help_text or ''} for e in self.explainer_ids],
        }
        for src in self.source_ids:
            data['sources'].append({
                'name': src.name, 'sequence': src.sequence, 'source_type': src.source_type, 'model': model_of(src),
                'domain': src.domain, 'date_path': src.date_path, 'date_mode': src.date_mode,
                'company_path': src.company_path, 'context_expr': src.context_expr, 'compute_mode': src.compute_mode,
                'account_codes': src.account_codes, 'account_type_filter': src.account_type_filter,
                'posted_only': src.posted_only, 'sheet_name': src.sheet_name, 'header_row': src.header_row,
                'decimal_separator': src.decimal_separator, 'date_format': src.date_format, 'row_filter': src.row_filter,
                'sql_query': src.sql_query, 'remote_url': src.remote_url, 'remote_db': src.remote_db,
                'remote_model': src.remote_model, 'remote_domain': src.remote_domain,
                'reference_path': src.reference_path, 'label_path': src.label_path,
                'merge_into': src.merge_into_id.name or False, 'as_superuser': src.as_superuser,
                'report_xmlid': src.report_id.get_external_id().get(src.report_id.id) if src.report_id else False,
                'report_unfold': src.report_unfold, 'report_line_codes': src.report_line_codes,
                'report_all_entries': src.report_all_entries,
                'remote_login': src.remote_login, 'delimiter': src.delimiter,
                'keys': [{'key': k.key_id.name, 'path': k.path, 'expression': k.expression} for k in src.key_ids],
                'measures': [{'measure': m.measure_id.name, 'path': m.path, 'aggregator': m.aggregator, 'factor': m.factor,
                              'expression': m.expression, 'constant': m.constant} for m in src.measure_ids],
            })
        return data

    @api.model
    def _import_dict(self, data, overrides=None):
        """Create a comparison from a dictionary (export file or recipe). Skips parts whose model is missing."""
        if data.get('format') not in (None, 'prisma_reconcile/1'):
            raise UserError(self.env._('This file is not an exported reconciliation.'))
        IrModel = self.env['ir.model']
        category = False
        if data.get('category'):
            category = self.env['recon.category'].search([('name', '=', data['category'])], limit=1) or \
                self.env['recon.category'].create({'name': data['category']})
        vals = {k: data[k] for k in ('name', 'code', 'mode', 'period_mode', 'period_preset', 'date_grouping',
                                     'company_mode', 'ignore_zero', 'description', 'auto_certify',
                                     'auto_certify_amount', 'require_review') if k in data}
        vals['category_id'] = category.id if category else False
        vals['recipe_code'] = data.get('recipe_code')
        vals.update(overrides or {})
        comparison = self.create(vals)
        keys = {}
        for k in data.get('keys', []):
            keys[k['name']] = self.env['recon.key'].create(dict(k, comparison_id=comparison.id))
        measures = {}
        for m in data.get('measures', []):
            measures[m['name']] = self.env['recon.measure'].create(dict(m, comparison_id=comparison.id))
        sources = {}
        for s in data.get('sources', []):
            svals = {k: v for k, v in s.items() if k not in ('model', 'keys', 'measures', 'accounts', 'journals', 'merge_into',
                                                              'report_xmlid')}
            if s.get('report_xmlid'):
                report = self.env.ref(s['report_xmlid'], raise_if_not_found=False)
                if not report:
                    raise UserError(self.env._('The report %s is not installed.', s['report_xmlid']))
                svals['report_id'] = report.id
            if s.get('model'):
                model = IrModel._get(s['model'])
                if not model:
                    raise UserError(self.env._('The model %s is not installed.', s['model']))
                svals['model_id'] = model.id
            svals['comparison_id'] = comparison.id
            if svals.get('source_type') == 'sql' and not self.env.user.has_group('base.group_system'):
                svals['source_type'] = 'constant'
            src = self.env['recon.source'].create(svals)
            sources[s['name']] = src
            for k in s.get('keys', []):
                if k.get('key') in keys:
                    self.env['recon.source.key'].create({'source_id': src.id, 'key_id': keys[k['key']].id,
                                                         'path': k.get('path'), 'expression': k.get('expression')})
            for m in s.get('measures', []):
                if m.get('measure') in measures:
                    self.env['recon.source.measure'].create({
                        'source_id': src.id, 'measure_id': measures[m['measure']].id, 'path': m.get('path'),
                        'aggregator': m.get('aggregator') or 'sum', 'factor': m.get('factor', 1.0) or 1.0,
                        'expression': m.get('expression'), 'constant': m.get('constant') or 0.0})
        for s in data.get('sources', []):
            if s.get('merge_into') in sources:
                sources[s['name']].merge_into_id = sources[s['merge_into']]
        for mp in data.get('maps', []):
            if mp.get('key') in keys:
                self.env['recon.key.map'].create({
                    'comparison_id': comparison.id, 'key_id': keys[mp['key']].id,
                    'source_id': sources[mp['source']].id if mp.get('source') in sources else False,
                    'from_value': mp['from'], 'to_value': mp['to']})
        for r in data.get('rules', []):
            self.env['recon.match.rule'].create(dict(r, comparison_id=comparison.id))
        for e in data.get('explainers', []):
            model = IrModel._get(e.get('model')) if e.get('model') else False
            if not model:
                continue
            reason = self.env['recon.reason'].search([('name', '=', e.get('reason'))], limit=1) or \
                self.env['recon.reason'].create({'name': e.get('reason') or e['name']})
            evals = {k: v for k, v in e.items() if k not in ('model', 'reason')}
            evals.update(comparison_id=comparison.id, model_id=model.id, reason_id=reason.id)
            self.env['recon.explainer'].create(evals)
        return comparison


class ReconExplainerHelpers(models.Model):
    _inherit = 'recon.explainer'

    def explainer_amount_ok(self, line, amount, tolerance):
        """True when the amount found explains the difference of the line (either sign)."""
        if not self.amount_path:
            return False
        diff = line.difference if line.status != 'only_base' else -line.base_value
        if line.status == 'only_other':
            diff = line.other_value
        return abs(abs(amount) - abs(diff)) <= tolerance and abs(diff) > tolerance
