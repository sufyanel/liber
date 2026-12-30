import hashlib
import json
import logging
import time as time_mod
from collections import defaultdict

from odoo import _, api, fields, models
from odoo.modules import module as odoo_module
from odoo.exceptions import AccessError, UserError
from odoo.fields import Domain
from odoo.tools import html_escape

_logger = logging.getLogger(__name__)

LINE_STATUS = [
    ('matched', 'Matching'),
    ('different', 'Different'),
    ('only_base', 'Only in A'),
    ('only_other', 'Only in B'),
]
RESOLUTION = [
    ('open', 'To Explain'),
    ('explained', 'Explained'),
    ('to_fix', 'To Correct'),
    ('fixed', 'Corrected'),
    ('accepted', 'Accepted'),
]


class ReconRun(models.Model):
    _name = 'recon.run'
    _description = 'Reconciliation Result'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _order = 'run_date desc, id desc'

    name = fields.Char(default='/', readonly=True, copy=False)
    comparison_id = fields.Many2one('recon.comparison', required=True, ondelete='cascade', index=True, tracking=True)
    category_id = fields.Many2one(related='comparison_id.category_id', store=True)
    mode = fields.Selection(related='comparison_id.mode')
    date_from = fields.Date(string='From')
    date_to = fields.Date(string='To')
    period_label = fields.Char(compute='_compute_period_label')
    company_ids = fields.Many2many('res.company', string='Companies')
    currency_id = fields.Many2one('res.currency', compute='_compute_currency')
    origin = fields.Selection([('manual', 'Manual'), ('schedule', 'Scheduled'), ('api', 'API')], default='manual')
    state = fields.Selection([
        ('queued', 'Queued'), ('draft', 'Not Checked'), ('running', 'Running'), ('done', 'Done'), ('error', 'Error'),
    ], default='draft', tracking=True)
    result = fields.Selection([
        ('clean', 'Matching'), ('explained', 'Explained'), ('differences', 'Differences'),
    ], tracking=True)
    review_state = fields.Selection([
        ('draft', 'Draft'), ('to_review', 'To Approve'), ('approved', 'Approved'),
        ('auto', 'Auto-Approved'), ('reopened', 'Reopened'),
    ], default='draft', tracking=True, string='Approval')
    prepared_by = fields.Many2one('res.users', readonly=True, string='Prepared by')
    prepared_on = fields.Datetime(readonly=True)
    approved_by = fields.Many2one('res.users', readonly=True, string='Approved by')
    approved_on = fields.Datetime(readonly=True, string='Approved on')
    run_date = fields.Datetime(readonly=True, string='Checked on')
    duration = fields.Float(readonly=True, string='Duration (s)')
    error = fields.Text(readonly=True)
    timings = fields.Text(readonly=True)
    note = fields.Html(string='Conclusion')
    side_a_name = fields.Char(compute='_compute_side_names', string='Side a')
    side_b_name = fields.Char(compute='_compute_side_names', string='Side B')

    @api.depends('comparison_id.source_ids.name', 'comparison_id.source_ids.sequence')
    def _compute_side_names(self):
        for run in self:
            columns = run.comparison_id._column_sources() if run.comparison_id else []
            run.side_a_name = columns[0].name if len(columns) > 0 else False
            run.side_b_name = columns[1].name if len(columns) > 1 else False
    is_simple = fields.Boolean(related='comparison_id.is_simple')

    line_ids = fields.One2many('recon.run.line', 'run_id', string='Lines')
    summary_ids = fields.One2many('recon.run.summary', 'run_id', string='Totals')
    finding_ids = fields.One2many('recon.run.finding', 'run_id', string='Automatic Check Findings')
    run_finding_ids = fields.One2many('recon.run.finding', 'run_id', domain=[('line_id', '=', False)], string='General Findings')

    line_count = fields.Integer(readonly=True)
    matched_count = fields.Integer(readonly=True)
    different_count = fields.Integer(readonly=True)
    only_base_count = fields.Integer(readonly=True)
    only_other_count = fields.Integer(readonly=True)
    stored_line_count = fields.Integer(compute='_compute_live_counts')
    open_count = fields.Integer(compute='_compute_live_counts', string='To Explain')
    explained_count = fields.Integer(compute='_compute_live_counts')
    finding_count = fields.Integer(compute='_compute_live_counts')
    total_base = fields.Float(readonly=True, string='Total A')
    total_other = fields.Float(readonly=True, string='Total B')
    total_difference = fields.Float(readonly=True, string='Difference (B - A)')
    total_abs_difference = fields.Float(readonly=True, string='Sum of Differences')
    unexplained_difference = fields.Float(compute='_compute_unexplained', store=True, string='Still to Explain')
    fingerprint = fields.Char(readonly=True, copy=False)
    changed_after_approval = fields.Boolean(readonly=True, tracking=True)
    previous_run_id = fields.Many2one('recon.run', readonly=True)
    last_check_id = fields.Many2one('recon.run', readonly=True, string='Last Check',
                                    help='The check done before this one, used for the Change column.')
    next_step = fields.Html(compute='_compute_next_step', sanitize=False, string='Next Step')
    is_latest = fields.Boolean(string='Latest for Its Period', readonly=True, index=True,
                               help='The most recent run of this comparison for the same period and companies.')
    config_snapshot = fields.Text(readonly=True)
    primary_measure_name = fields.Char(compute='_compute_currency')

    @api.depends('date_from', 'date_to')
    def _compute_period_label(self):
        for run in self:
            if run.date_from and run.date_to:
                run.period_label = '%s - %s' % (run.date_from, run.date_to)
            elif run.date_to:
                run.period_label = self.env._('Up to %s', run.date_to)
            else:
                run.period_label = self.env._('All dates')

    @api.depends('comparison_id', 'company_ids')
    def _compute_currency(self):
        for run in self:
            run.currency_id = run.comparison_id.currency_id or (run.company_ids[:1] or self.env.company).currency_id
            run.primary_measure_name = run.comparison_id.primary_measure_id.name

    @api.depends('line_ids.resolution', 'line_ids.status')
    def _compute_live_counts(self):
        for run in self:
            lines = run.line_ids
            run.stored_line_count = len(lines)
            run.open_count = len(lines.filtered(lambda l: l.status != 'matched' and l.resolution == 'open'))
            run.explained_count = len(lines.filtered(lambda l: l.status != 'matched' and l.resolution != 'open'))
            run.finding_count = len(run.finding_ids)

    @api.depends('line_ids.resolution', 'line_ids.max_difference', 'line_ids.status')
    def _compute_unexplained(self):
        for run in self:
            run.unexplained_difference = sum(l.max_difference for l in run.line_ids
                                             if l.status != 'matched' and l.resolution in ('open', 'to_fix'))

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('name', '/') == '/':
                vals['name'] = self.env['ir.sequence'].next_by_code('recon.run') or '/'
        return super().create(vals_list)

    # ------------------------------------------------------------------
    # Computing
    # ------------------------------------------------------------------
    def _compute_results(self):
        for run in self:
            run._compute_one()

    @api.depends('state', 'result', 'review_state', 'line_ids.resolution', 'approved_by', 'approved_on', 'suggestion_ids.state')
    def _compute_next_step(self):
        for run in self:
            open_lines = len(run.line_ids.filtered(lambda l: l.status != 'matched' and l.resolution == 'open'))
            if run.state == 'error':
                text = _('<b>Next step:</b> the check could not be done. Read the red message, correct the reconciliation '
                         'with the Configuration button and click Check Again.')
            elif run.state in ('queued', 'running', 'draft'):
                text = _('<b>Next step:</b> wait until the check is done, then reload the page.')
            elif run.review_state in ('approved', 'auto'):
                text = _('<b>Done.</b> Approved by %(user)s. Click Print for the working paper.',
                         user=run.approved_by.name or _('Odoo'))
            elif run.review_state == 'to_review':
                text = _('<b>Next step:</b> a reviewer checks the lines and the conclusion, then clicks Approve.')
            elif open_lines and run.suggestion_count:
                text = _('<b>Next step:</b> Odoo found the likely cause of %(found)s difference(s). Open the '
                         '<b>Suggestions</b> tab, read each one and click <b>Apply</b> to fix it. %(count)s line(s) still '
                         'need a reason.', found=len(run.suggestion_ids.filtered(lambda s: s.state == 'new').line_id),
                         count=open_lines)
            elif open_lines:
                text = _('<b>Next step:</b> %(count)s line(s) in red still need a reason. Pick a Reason on each one below, '
                         'or use Results &gt; Differences to Explain to do several at once. Click A or B to see the records '
                         'behind an amount.', count=open_lines)
            elif run.result == 'clean':
                text = _('<b>Both sides agree.</b> Click Send for Approval, or simply keep this result.')
            else:
                text = _('<b>Next step:</b> every difference has a reason. Write a short Conclusion and click Send for Approval.')
            run.next_step = text

    def _compute_one(self):
        self.ensure_one()
        comparison = self.comparison_id
        if self.review_state in ('approved', 'auto'):
            raise UserError(self.env._('Result %s is approved. Reopen it before checking it again.', self.name))
        started = time_mod.time()
        self.write({'state': 'running', 'error': False})
        self.line_ids.unlink()
        self.finding_ids.unlink()
        self.summary_ids.unlink()
        try:
            with self.env.cr.savepoint():
                result = comparison._execute(self.date_from, self.date_to, self.company_ids.ids)
        except Exception as exc:  # noqa: BLE001 - shown on the run
            _logger.info('Reconciliation %s failed', self.name, exc_info=True)
            self.write({'state': 'error', 'error': str(exc), 'run_date': fields.Datetime.now(),
                        'duration': round(time_mod.time() - started, 2)})
            return
        self._store_result(result)
        self._fill_changes()
        comparison._explain(self, self.line_ids)
        self._carry_forward()
        self._suggest()
        counts = result['counts']
        open_diff = self.line_ids.filtered(lambda l: l.status != 'matched' and l.resolution in ('open', 'to_fix'))
        unstored_diffs = sum(counts.get(s, 0) for s in ('different', 'only_base', 'only_other')) - \
            len(self.line_ids.filtered(lambda l: l.status != 'matched'))
        if not any(counts.get(s) for s in ('different', 'only_base', 'only_other')):
            result_state = 'clean'
        elif not open_diff and unstored_diffs <= 0:
            result_state = 'explained'
        else:
            result_state = 'differences'
        previous = self.search([('comparison_id', '=', comparison.id), ('id', '!=', self.id), ('state', '=', 'done'),
                                ('date_from', '=', self.date_from), ('date_to', '=', self.date_to)],
                               order='run_date desc, id desc').filtered(lambda r: set(r.company_ids.ids) == set(self.company_ids.ids))[:1]
        same_period = self.search([('comparison_id', '=', comparison.id), ('id', '!=', self.id), ('is_latest', '=', True),
                                   ('date_from', '=', self.date_from), ('date_to', '=', self.date_to)]).filtered(
            lambda r: set(r.company_ids.ids) == set(self.company_ids.ids))
        same_period.write({'is_latest': False})
        self.write({
            'is_latest': True,
            'state': 'done', 'result': result_state, 'run_date': fields.Datetime.now(),
            'duration': round(time_mod.time() - started, 2),
            'timings': json.dumps(result.get('timings') or {}),
            'fingerprint': self._fingerprint_of(result), 'previous_run_id': previous.id,
            'config_snapshot': json.dumps(comparison._export_dict(), default=str)[:200000],
        })
        approved = self.search([('comparison_id', '=', comparison.id), ('id', '!=', self.id),
                                ('review_state', 'in', ('approved', 'auto')), ('date_from', '=', self.date_from),
                                ('date_to', '=', self.date_to), ('changed_after_approval', '=', False)])
        for old in approved.filtered(lambda r: set(r.company_ids.ids) == set(self.company_ids.ids)):
            if old.fingerprint and old.fingerprint != self.fingerprint:
                old._flag_changed(self.name)
        self._auto_certify()
        comparison._notify(self, previous)

    def _fill_changes(self):
        """Difference of the same line at the last check, so a growing difference stands out."""
        last = self.search([('comparison_id', '=', self.comparison_id.id), ('id', '!=', self.id), ('state', '=', 'done')],
                           order='run_date desc, id desc', limit=1)
        self.last_check_id = last
        if not last:
            return
        before = {l.key_text: l.difference for l in last.line_ids}
        for line in self.line_ids:
            line.last_difference = before.get(line.key_text, 0.0)
            line.difference_change = line.difference - line.last_difference

    def _store_result(self, result):
        comparison = self.comparison_id
        primary = comparison.primary_measure_id or comparison.measure_ids[:1]
        sources = comparison._column_sources()
        base, other = sources[:1], sources[1:2]
        summary_vals = []
        totals = result['summary']
        for measure in comparison.measure_ids:
            base_total = totals.get((measure.id, base.id), 0.0)
            for src in sources:
                total = totals.get((measure.id, src.id), 0.0)
                summary_vals.append({'run_id': self.id, 'measure_id': measure.id, 'source_id': src.id, 'total': total,
                                     'difference': total - base_total if src != base else 0.0})
        self.env['recon.run.summary'].create(summary_vals)
        lines = result['lines']
        keep = [l for l in lines if comparison.store_matched or l['status'] != 'matched']
        keep = keep[:max(comparison.line_limit or 50000, 1)]
        line_vals = []
        for seq, line in enumerate(keep, start=1):
            line_vals.append({
                'run_id': self.id, 'sequence': seq, 'key_text': '\x1f'.join(line['key']), 'name': line['label'][:500],
                'key_labels': line['labels'], 'status': line['status'], 'base_value': line['base_value'],
                'other_value': line['other_value'], 'difference': line['difference'],
                'max_difference': line['max_difference'], 'drills': line['drills'], 'counts': line['counts'],
                'rule_name': line.get('rule'), 'other_source_id': line.get('other_source_id') or other.id or False,
                'value_ids': [(0, 0, v) for v in line['values']],
                'row_ids': [(0, 0, r) for r in line.get('rows', [])],
            })
        for start in range(0, len(line_vals), 2000):
            self.env['recon.run.line'].with_context(recon_system=True).create(line_vals[start:start + 2000])
        counts = result['counts']
        p_base = totals.get((primary.id, base.id), 0.0)
        p_other = totals.get((primary.id, other.id), 0.0) if other else 0.0
        self.write({
            'line_count': len(lines), 'matched_count': counts.get('matched', 0),
            'different_count': counts.get('different', 0), 'only_base_count': counts.get('only_base', 0),
            'only_other_count': counts.get('only_other', 0), 'total_base': p_base, 'total_other': p_other,
            'total_difference': p_other - p_base, 'total_abs_difference': sum(l['max_difference'] for l in lines),
        })

    def _fingerprint_of(self, result):
        digest = hashlib.sha1()
        for line in sorted(result['lines'], key=lambda l: l['key']):
            digest.update(repr((line['key'], [round(v['value'], 2) for v in line['values']])).encode())
        return digest.hexdigest()

    def _carry_forward(self):
        """Keep explanations given in the previous run of the same period when the difference is the same."""
        previous = self.search([('comparison_id', '=', self.comparison_id.id), ('id', '!=', self.id),
                                ('state', '=', 'done'), ('date_from', '=', self.date_from), ('date_to', '=', self.date_to)],
                               order='run_date desc, id desc', limit=5).filtered(
            lambda r: set(r.company_ids.ids) == set(self.company_ids.ids))[:1]
        if not previous:
            return
        old = {l.key_text: l for l in previous.line_ids if l.resolution != 'open' or l.note or l.assigned_user_id}
        for line in self.line_ids.filtered(lambda l: l.status != 'matched'):
            prev = old.get(line.key_text)
            if prev and abs(prev.difference - line.difference) < 0.005 and line.resolution == 'open':
                line.with_context(recon_system=True).write({
                    'reason_id': prev.reason_id.id, 'resolution': prev.resolution, 'note': prev.note,
                    'assigned_user_id': prev.assigned_user_id.id, 'carried_forward': True,
                })

    def _auto_certify(self):
        comparison = self.comparison_id
        rule = comparison.auto_certify
        ok = False
        if rule == 'clean':
            ok = self.result in ('clean', 'explained')
        elif rule == 'threshold':
            ok = self.unexplained_difference <= (comparison.auto_certify_amount or 0.0)
        elif rule == 'zero':
            ok = all(abs(s.total) < 0.005 for s in self.summary_ids)
        if ok:
            self.write({'review_state': 'auto', 'approved_on': fields.Datetime.now(), 'approved_by': False})
            self.message_post(body=self.env._('Approved automatically (%s).',
                                              dict(comparison._fields['auto_certify'].selection).get(rule)))

    def _flag_changed(self, by):
        self.write({'changed_after_approval': True})
        self.message_post(body=self.env._('The numbers changed after approval (seen by %s). Check and approve again.', by))
        user = self.comparison_id.preparer_id
        if user:
            self.activity_schedule('mail.mail_activity_data_warning', user_id=user.id,
                                   summary=self.env._('%s changed after approval', self.name))

    @api.model
    def _cron_process_queue(self):
        for run in self.search([('state', '=', 'queued')], limit=20):
            run._compute_one()
            if not odoo_module.current_test:
                self.env.cr.commit()

    # ------------------------------------------------------------------
    # Review
    # ------------------------------------------------------------------
    def action_recompute(self):
        for run in self:
            run._compute_one()
        return True

    def action_submit(self):
        for run in self:
            if run.state != 'done':
                raise UserError(self.env._('Check it first, then send it for approval.'))
            run.write({'review_state': 'to_review', 'prepared_by': self.env.user.id, 'prepared_on': fields.Datetime.now()})
            reviewers = run.comparison_id.reviewer_ids
            for user in reviewers[:5]:
                run.activity_schedule('mail.mail_activity_data_todo', user_id=user.id,
                                      summary=self.env._('Review %s', run.name))
        return True

    def action_approve(self):
        if not self.env.user.has_group('prisma_reconcile.group_recon_reviewer'):
            raise AccessError(self.env._('Only reviewers can approve reconciliations.'))
        for run in self:
            comparison = run.comparison_id
            if run.state != 'done':
                raise UserError(self.env._('Check it first, then approve it.'))
            if comparison.reviewer_ids and self.env.user not in comparison.reviewer_ids \
                    and not self.env.user.has_group('prisma_reconcile.group_recon_manager'):
                raise AccessError(self.env._('You are not a reviewer of %s.', comparison.name))
            if comparison.segregate and run.prepared_by == self.env.user:
                raise UserError(self.env._('You prepared this result, so another reviewer must approve it.'))
            run.write({'review_state': 'approved', 'approved_by': self.env.user.id,
                       'approved_on': fields.Datetime.now(), 'changed_after_approval': False})
            run.activity_feedback(['mail.mail_activity_data_todo'])
        return True

    def action_reopen(self):
        if not self.env.user.has_group('prisma_reconcile.group_recon_reviewer'):
            raise AccessError(self.env._('Only reviewers can reopen reconciliations.'))
        self.write({'review_state': 'reopened', 'approved_by': False, 'approved_on': False})
        return True

    def action_open(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_window', 'res_model': 'recon.run', 'res_id': self.id, 'view_mode': 'form',
                'name': self.name, 'target': 'current'}

    def action_open_lines(self):
        self.ensure_one()
        action = self.env['ir.actions.act_window']._for_xml_id('prisma_reconcile.action_recon_run_line')
        action['domain'] = [('run_id', '=', self.id)]
        action['context'] = {'search_default_open': 1, 'default_run_id': self.id}
        action['name'] = self.env._('To Explain: %s', self.name)
        return action

    def action_open_comparison(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_window', 'res_model': 'recon.comparison', 'res_id': self.comparison_id.id,
                'view_mode': 'form', 'views': [(False, 'form')]}

    def action_open_findings(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_window', 'res_model': 'recon.run.finding', 'view_mode': 'list,form',
                'domain': [('run_id', '=', self.id)], 'name': self.env._('Automatic Checks: %s', self.name)}

    def action_export_xlsx(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_url', 'url': '/recon/run/%s/xlsx' % self.id, 'target': 'self'}

    def action_print(self):
        return self.env.ref('prisma_reconcile.action_report_recon_run').report_action(self)


class ReconRunLine(models.Model):
    _name = 'recon.run.line'
    _description = 'Reconciliation Result Line'
    _order = 'run_id desc, sequence, id'

    run_id = fields.Many2one('recon.run', required=True, ondelete='cascade', index=True)
    comparison_id = fields.Many2one(related='run_id.comparison_id', store=True, index=True)
    run_review_state = fields.Selection(related='run_id.review_state')
    run_date_to = fields.Date(related='run_id.date_to', store=True, string='Period End')
    run_is_latest = fields.Boolean(related='run_id.is_latest', store=True, string='Latest Run')
    run_is_simple = fields.Boolean(related='run_id.is_simple')
    sequence = fields.Integer()
    key_text = fields.Char(index=True)
    last_difference = fields.Float(readonly=True, string='Difference at Last Check')
    difference_change = fields.Float(readonly=True, string='Change Since Last Check',
                                     help='How much the difference grew or shrank since the last check.')
    name = fields.Char(string='Line')
    key_labels = fields.Json()
    status = fields.Selection(LINE_STATUS, required=True, default='matched', index=True, string='Match')
    base_value = fields.Float(string='A')
    other_value = fields.Float(string='B')
    difference = fields.Float(string='Difference (B - A)')
    max_difference = fields.Float(string='Largest Difference', help='Largest absolute difference of the main measure across sources.')
    diff_pct = fields.Float(compute='_compute_pct', string='Difference %')
    drills = fields.Json()
    counts = fields.Json()
    count_label = fields.Char(compute='_compute_count_label', string='Records')
    value_ids = fields.One2many('recon.run.value', 'line_id', string='Values')
    row_ids = fields.One2many('recon.run.row', 'line_id', string='Matched Transactions')
    finding_ids = fields.One2many('recon.run.finding', 'line_id', string='Found by Checks')
    finding_count = fields.Integer(compute='_compute_finding_count', store=True)
    reason_id = fields.Many2one('recon.reason', index=True)
    resolution = fields.Selection(RESOLUTION, default='open', required=True, index=True, string='Status')
    note = fields.Text(string='Explanation')
    assigned_user_id = fields.Many2one('res.users', string='Assigned to')
    rule_name = fields.Char(string='Matched by Rule')
    other_source_id = fields.Many2one('recon.source', string='Compared Source')
    carried_forward = fields.Boolean(help='The explanation was copied from the previous run of the same period.')
    adjustment_move_id = fields.Many2one('account.move', string='Adjustment Entry', readonly=True)

    @api.depends('base_value', 'difference')
    def _compute_pct(self):
        for line in self:
            line.diff_pct = (line.difference / line.base_value * 100.0) if line.base_value else 0.0

    @api.depends('counts')
    def _compute_count_label(self):
        for line in self:
            counts = line.counts or {}
            sources = line.run_id.comparison_id._column_sources()
            parts = []
            for src in sources:
                if str(src.id) in counts and src.source_type != 'constant':
                    parts.append('%s: %s' % (src.letter, counts[str(src.id)]))
            line.count_label = ', '.join(parts)

    @api.depends('finding_ids')
    def _compute_finding_count(self):
        for line in self:
            line.finding_count = len(line.finding_ids)

    @api.onchange('reason_id')
    def _onchange_reason(self):
        if self.reason_id and self.resolution == 'open':
            self.resolution = self.reason_id.resolution

    def write(self, vals):
        if not self.env.context.get('recon_system') and any(
                l.run_id.review_state in ('approved', 'auto') for l in self):
            raise UserError(self.env._('This result is approved. Reopen it to change its lines.'))
        if 'reason_id' in vals and vals.get('reason_id') and 'resolution' not in vals:
            reason = self.env['recon.reason'].browse(vals['reason_id'])
            if all(l.resolution == 'open' for l in self):
                vals['resolution'] = reason.resolution
        return super().write(vals)

    def _drill_action(self, source):
        self.ensure_one()
        drills = (self.drills or {}).get(str(source.id)) or []
        if source.source_type == 'constant':
            return self.action_open_line()
        if source.source_type == 'report' and source.report_id:
            return {'type': 'ir.actions.client', 'tag': 'account_report', 'name': source.report_id.name,
                    'context': {'report_id': source.report_id.id}}
        if self.row_ids:
            rows = self.row_ids.filtered(lambda r: r.source_id == source and r.res_model and r.res_id)
            if rows:
                return {'type': 'ir.actions.act_window', 'res_model': rows[0].res_model, 'view_mode': 'list,form',
                        'domain': [('id', 'in', rows.mapped('res_id'))], 'name': source.name}
            if self.row_ids.filtered(lambda r: r.source_id == source):
                return self.action_open_line()
        if not drills:
            raise UserError(self.env._('There is nothing to open for %s on this line.', source.name))
        first = drills[0]
        if first.get('origin') in ('file', 'sql', 'remote'):
            rows = []
            for d in drills:
                rows += d.get('file_rows') or []
            return self.env['recon.file.wizard'].open_rows(source, rows, self.name)
        if first.get('origin') == 'report' and source.report_id:
            return {'type': 'ir.actions.client', 'tag': 'account_report', 'name': source.report_id.name,
                    'context': {'report_id': source.report_id.id}}
        model = first.get('model')
        if not model:
            raise UserError(self.env._('There is nothing to open for %s on this line.', source.name))
        if any(d.get('domain') is None for d in drills):
            domain = Domain('id', 'in', [i for d in drills for i in d.get('ids', [])])
        else:
            domain = Domain.OR([Domain(d['domain']) for d in drills])
        ctx = {'allowed_company_ids': self.run_id.company_ids.ids} if self.run_id.company_ids else {}
        return {'type': 'ir.actions.act_window', 'res_model': model, 'view_mode': 'list,form',
                'domain': list(domain), 'name': '%s - %s' % (source.name, self.name), 'context': ctx}

    def action_open_base(self):
        sources = self.run_id.comparison_id._column_sources()
        return self._drill_action(sources[:1])

    def action_open_other(self):
        sources = self.run_id.comparison_id._column_sources()
        return self._drill_action(self.other_source_id or sources[1:2])

    def action_open_line(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_window', 'res_model': 'recon.run.line', 'res_id': self.id, 'view_mode': 'form',
                'target': 'new', 'name': self.name}

    def action_set_resolution(self):
        return {'type': 'ir.actions.act_window', 'res_model': 'recon.line.wizard', 'view_mode': 'form', 'target': 'new',
                'context': {'active_ids': self.ids}, 'name': self.env._('Explain Differences')}

    def action_adjust(self):
        return {'type': 'ir.actions.act_window', 'res_model': 'recon.adjust.wizard', 'view_mode': 'form', 'target': 'new',
                'context': {'active_ids': self.ids}, 'name': self.env._('Create Adjustment')}


class ReconRunValue(models.Model):
    _name = 'recon.run.value'
    _description = 'Reconciliation Value'
    _order = 'line_id, measure_id, source_id'

    line_id = fields.Many2one('recon.run.line', required=True, ondelete='cascade', index=True)
    measure_id = fields.Many2one('recon.measure', ondelete='cascade')
    source_id = fields.Many2one('recon.source', ondelete='cascade')
    letter = fields.Char(related='source_id.letter')
    value = fields.Float()
    difference = fields.Float(string='Difference vs a')
    matched = fields.Boolean(string='Within Tolerance')

    def action_open(self):
        self.ensure_one()
        return self.line_id._drill_action(self.source_id)


class ReconRunRow(models.Model):
    _name = 'recon.run.row'
    _description = 'Matched Transaction'
    _order = 'line_id, source_id, date, id'

    line_id = fields.Many2one('recon.run.line', required=True, ondelete='cascade', index=True)
    source_id = fields.Many2one('recon.source', ondelete='cascade')
    letter = fields.Char(related='source_id.letter')
    key_label = fields.Char(string='Key')
    description = fields.Char()
    reference = fields.Char()
    date = fields.Date()
    amount = fields.Float()
    res_model = fields.Char()
    res_id = fields.Integer()
    file_row = fields.Integer(string='File Row')

    def action_open(self):
        self.ensure_one()
        if not (self.res_model and self.res_id):
            raise UserError(self.env._('This line comes from a file (row %s) and cannot be opened.', self.file_row or '?'))
        return {'type': 'ir.actions.act_window', 'res_model': self.res_model, 'res_id': self.res_id,
                'view_mode': 'form', 'target': 'current'}


class ReconRunFinding(models.Model):
    _name = 'recon.run.finding'
    _description = 'Found by an Automatic Check'
    _order = 'run_id, line_id, id'

    run_id = fields.Many2one('recon.run', required=True, ondelete='cascade', index=True)
    line_id = fields.Many2one('recon.run.line', ondelete='cascade', index=True)
    line_name = fields.Char(related='line_id.name', string='Line Key')
    explainer_id = fields.Many2one('recon.explainer', ondelete='set null', string='Check')
    reason_id = fields.Many2one('recon.reason')
    count = fields.Integer(string='Records Found')
    amount = fields.Float()
    explains = fields.Boolean(string='Explains the Difference')
    res_model = fields.Char()
    res_ids = fields.Json()
    note = fields.Char()
    help_text = fields.Text(related='explainer_id.help_text', string='What to Do')

    def action_open(self):
        self.ensure_one()
        if not self.res_model:
            raise UserError(self.env._('Nothing to open.'))
        return {'type': 'ir.actions.act_window', 'res_model': self.res_model, 'view_mode': 'list,form',
                'domain': [('id', 'in', self.res_ids or [])], 'name': self.explainer_id.name or self.env._('Records')}


class ReconRunSummary(models.Model):
    _name = 'recon.run.summary'
    _description = 'Reconciliation Totals'
    _order = 'run_id, measure_id, source_id'

    run_id = fields.Many2one('recon.run', required=True, ondelete='cascade', index=True)
    measure_id = fields.Many2one('recon.measure', ondelete='cascade')
    source_id = fields.Many2one('recon.source', ondelete='cascade')
    letter = fields.Char(related='source_id.letter')
    total = fields.Float()
    difference = fields.Float(string='Difference vs a')
