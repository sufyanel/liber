"""Resolution engine: after every check, look for the likely cause of each difference and offer a fix.

Each finding is a suggestion with a plain sentence, the amount it explains, how sure we are and one button.
Causes looked for, on any reconciliation:

* rounding: a difference of one unit or less
* opposite sign: most lines show the same amount with the other sign on side B
* booked under another key: the same amount is missing on one line and extra on another
  (wrong account, wrong customer, a code written differently in a file)
* timing: records dated just before or after the period that would close the gap
* draft: documents for this line that are still in draft
* duplicate: the same document entered twice
* automatic checks: what the configured checks found
* nothing found: a record exists on one side only

Fixes never post anything silently. Posting drafts, moving an amount to the right account and changing the
setup only happen when the user clicks Apply on that suggestion. Assigning a reason can be done for many
lines at once with Apply Safe Suggestions.
"""
import logging
import re
from collections import defaultdict
from datetime import timedelta
from difflib import SequenceMatcher

from odoo import api, fields, models
from odoo.exceptions import UserError
from odoo.fields import Domain
from odoo.tools.safe_eval import safe_eval

_logger = logging.getLogger(__name__)

WINDOW_DAYS = 15
SAFE_ACTIONS = ('accept', 'reason')
INVOICEABLE = ('sale.order.line', 'purchase.order.line', 'sale.order', 'purchase.order')
REF_RE = re.compile(r'^([\w.]+),(\d+(?:\+\d+)*)$')


def _norm(text):
    return re.sub(r'[\W_]+', '', str(text or '')).lower().lstrip('0')


class ReconSuggestion(models.Model):
    _name = 'recon.suggestion'
    _description = 'Reconciliation Suggestion'
    _order = 'confidence_rank, amount_abs desc, id'

    run_id = fields.Many2one('recon.run', required=True, ondelete='cascade', index=True)
    line_id = fields.Many2one('recon.run.line', ondelete='cascade', index=True, string='Line')
    line_name = fields.Char(related='line_id.name', string='Line Name')
    comparison_id = fields.Many2one(related='run_id.comparison_id', store=True, string='Reconciliation')
    kind = fields.Selection([
        ('rounding', 'Rounding'), ('sign', 'Opposite sign'), ('moved', 'Booked under another line'),
        ('mapping', 'Written differently'), ('timing', 'Timing'), ('draft', 'Draft documents'),
        ('duplicate', 'Possible duplicate'), ('finding', 'Automatic check'), ('missing', 'Not found'),
    ], required=True, string='Cause')
    title = fields.Char(required=True, string='What Was Found', help='The likely cause, in one sentence.')
    detail = fields.Text(string='Details', help='Why we think so and what the fix does.')
    amount = fields.Float(string='Explains', help='How much of the difference this cause explains.')
    amount_abs = fields.Float()
    confidence = fields.Selection([('high', 'Very likely'), ('medium', 'Likely'), ('low', 'Possible')],
                                  required=True, default='medium', string='How Sure',
                                  help='Very likely: the amounts agree exactly. Likely: they agree in part or by pattern. '
                                       'Possible: a hint only, check it yourself.')
    confidence_rank = fields.Integer(compute='_compute_rank', store=True)
    action = fields.Selection([
        ('accept', 'Accept'), ('reason', 'Mark explained'), ('post', 'Post the drafts'),
        ('reclass', 'Prepare a correction entry'), ('map', 'Add a value mapping'), ('flip', 'Reverse the sign of side B'),
        ('adjust', 'Create an adjustment'), ('invoice', 'Create the draft invoices'), ('open', 'Show the records'),
    ], required=True, string='Fix')
    action_label = fields.Char(string='Button', help='What clicking Apply does.')
    reason_id = fields.Many2one('recon.reason', string='Reason')
    res_model = fields.Char()
    res_ids = fields.Json()
    data = fields.Json()
    state = fields.Selection([('new', 'To Review'), ('applied', 'Applied'), ('dismissed', 'Dismissed')],
                             default='new', required=True, string='Status')
    safe = fields.Boolean(compute='_compute_rank', store=True,
                          help='Only gives a reason to the line, changes no accounting data.')

    @api.depends('confidence', 'action')
    def _compute_rank(self):
        ranks = {'high': 1, 'medium': 2, 'low': 3}
        for rec in self:
            rec.confidence_rank = ranks.get(rec.confidence, 9)
            rec.safe = rec.action in SAFE_ACTIONS

    # ---------- buttons ----------
    def action_open(self):
        self.ensure_one()
        if self.res_model and self.res_ids:
            return {'type': 'ir.actions.act_window', 'res_model': self.res_model, 'view_mode': 'list,form',
                    'domain': [('id', 'in', self.res_ids)], 'name': self.title, 'views': [(False, 'list'), (False, 'form')]}
        if self.line_id:
            return self.line_id.action_open_line()
        return False

    def action_dismiss(self):
        self.write({'state': 'dismissed'})
        return True

    def _check_open(self):
        run = self.run_id
        if run.review_state in ('approved', 'auto'):
            raise UserError(self.env._('This result is approved. Reopen it before applying suggestions.'))

    def action_apply(self):
        self.ensure_one()
        self._check_open()
        if self.action == 'open':
            return self.action_open()
        if self.state != 'new':
            raise UserError(self.env._('This suggestion was already applied or dismissed.'))
        handler = getattr(self, '_apply_%s' % self.action)
        self.state = 'applied'
        self.run_id.message_post(body=self.env._('Suggestion applied by %(user)s: %(title)s (%(fix)s)',
                                                 user=self.env.user.name, title=self.title, fix=self.action_label or self.action))
        result = handler()
        return result or True

    def _explain_line(self, resolution='explained', note=None):
        line = self.line_id.with_context(recon_system=True)
        if not line:
            return
        vals = {'resolution': resolution, 'note': note or self.title}
        if self.reason_id:
            vals['reason_id'] = self.reason_id.id
        line.write(vals)

    def _apply_accept(self):
        self._explain_line('accepted')

    def _apply_reason(self):
        self._explain_line('explained')
        for line in self.env['recon.run.line'].browse((self.data or {}).get('other_line_ids') or []).exists():
            line.with_context(recon_system=True).write({'resolution': 'explained', 'reason_id': self.reason_id.id,
                                                       'note': self.title})

    def _apply_open(self):
        return self.action_open()

    def _apply_invoice(self):
        run = self.run_id
        purchase = (self.res_model or '').startswith('purchase')
        orders = self.env[self.res_model].browse(self.res_ids or []).exists()
        if not orders:
            raise UserError(self.env._('These orders no longer exist.'))
        if self.res_model == 'sale.order':
            moves = orders._create_invoices()
        else:
            moves = self.env['account.move']
            for order in orders:
                result = order.action_create_invoice()
                moves |= self.env['account.move'].browse(result.get('res_id') or []) if result.get('res_id') else \
                    order.invoice_ids.filtered(lambda m: m.state == 'draft')
        self._explain_line('to_fix', self.env._('Draft %(n)s document(s) created: %(names)s. Confirm them, then check again.',
                                                n=len(moves), names=', '.join(m.name or '/' for m in moves)))
        if moves:
            # the documents cover whole orders, so other lines of the same orders clear too
            run.action_recompute()
        return {'type': 'ir.actions.act_window', 'res_model': 'account.move', 'view_mode': 'list,form',
                'domain': [('id', 'in', moves.ids)],
                'name': self.env._('Draft Bills') if purchase else self.env._('Draft Invoices'),
                'views': [(False, 'list'), (False, 'form')]} if moves else run._reload_action(self.env._('Nothing to invoice.'))

    def _apply_adjust(self):
        return self.line_id.action_adjust()

    def _apply_post(self):
        run = self.run_id
        records = self.env[self.res_model].browse(self.res_ids or []).exists()
        moves = records if self.res_model == 'account.move' else records.mapped('move_id')
        moves = moves.filtered(lambda m: m.state == 'draft')
        if not moves:
            raise UserError(self.env._('These documents are no longer in draft.'))
        moves.action_post()
        run.action_recompute()
        return run._reload_action(self.env._('%s draft document(s) posted. The check was done again.', len(moves)))

    def _apply_flip(self):
        run = self.run_id
        comparison = run.comparison_id
        source = self.env['recon.source'].browse((self.data or {}).get('source_id')).exists()
        if not source:
            raise UserError(self.env._('That side no longer exists.'))
        for mline in source.measure_ids:
            mline.factor = -(mline.factor or 1.0)
        comparison.message_post(body=self.env._('Sign of side "%s" reversed from a suggestion.', source.name))
        run.action_recompute()
        return run._reload_action(self.env._('Sign of "%s" reversed. The check was done again.', source.name))

    def _apply_map(self):
        run = self.run_id
        data = self.data or {}
        comparison = run.comparison_id
        key = self.env['recon.key'].browse(data.get('key_id')).exists() or comparison.key_ids[:1]
        self.env['recon.key.map'].create({
            'comparison_id': comparison.id, 'key_id': key.id, 'source_id': data.get('source_id') or False,
            'from_value': data['from_value'], 'to_value': data['to_value'],
            'note': self.env._('Added from a suggestion on %s', run.name),
        })
        run.action_recompute()
        return run._reload_action(self.env._('"%(a)s" now counts as "%(b)s". The check was done again.',
                                                     a=data['from_value'], b=data['to_value']))

    def _apply_reclass(self):
        data = self.data or {}
        comparison = self.run_id.comparison_id
        journal = comparison.adj_journal_id or self.env.company.recon_adj_journal_id or self.env['account.journal'].search(
            [('type', '=', 'general'), ('company_id', 'in', self.env.companies.ids)], limit=1)
        if not journal:
            raise UserError(self.env._('Set an Adjustment Journal in Settings first.'))
        amount = abs(data['amount'])
        wrong, right = data['wrong'], data['right']
        # take the amount away from where it was booked and put it where it belongs
        sign = 1 if data['amount'] > 0 else -1
        line_wrong = {'name': self.env._('Correction: %s', self.title)[:250], 'account_id': wrong['account_id'],
                      'partner_id': wrong.get('partner_id') or False,
                      'debit': amount if sign < 0 else 0.0, 'credit': amount if sign > 0 else 0.0}
        line_right = {'name': self.env._('Correction: %s', self.title)[:250], 'account_id': right['account_id'],
                      'partner_id': right.get('partner_id') or False,
                      'debit': amount if sign > 0 else 0.0, 'credit': amount if sign < 0 else 0.0}
        move = self.env['account.move'].create({
            'move_type': 'entry', 'journal_id': journal.id, 'date': self.run_id.date_to or fields.Date.context_today(self),
            'ref': self.env._('Reconciliation %s', self.run_id.name), 'line_ids': [(0, 0, line_wrong), (0, 0, line_right)],
        })
        self._explain_line('to_fix', self.env._('Correction entry %s prepared in draft. Post it, then check again.', move.name or ''))
        for line in self.env['recon.run.line'].browse(data.get('other_line_ids') or []).exists():
            line.with_context(recon_system=True).write({'resolution': 'to_fix', 'reason_id': self.reason_id.id,
                                                       'note': self.env._('See correction entry for %s', self.line_id.name)})
        return {'type': 'ir.actions.act_window', 'res_model': 'account.move', 'res_id': move.id, 'view_mode': 'form',
                'views': [(False, 'form')], 'name': self.env._('Correction Entry')}


class ReconRunLineSuggest(models.Model):
    _inherit = 'recon.run.line'

    suggestion_ids = fields.One2many('recon.suggestion', 'line_id', string='Suggestions')
    top_suggestion = fields.Char(compute='_compute_top_suggestion', string='Suggestion',
                                 help='The most likely cause Odoo found for this difference.')
    top_suggestion_id = fields.Many2one('recon.suggestion', compute='_compute_top_suggestion', string='Best Suggestion')

    @api.depends('suggestion_ids.state', 'suggestion_ids.title')
    def _compute_top_suggestion(self):
        for line in self:
            best = line.suggestion_ids.filtered(lambda s: s.state == 'new' and s.kind != 'missing').sorted(
                lambda s: (s.kind == 'records', s.confidence_rank, -s.amount_abs))[:1]  # a fix before "look at the records"
            line.top_suggestion_id = best
            line.top_suggestion = best.title if best else False

    def action_apply_top_suggestion(self):
        results = [line.top_suggestion_id.action_apply() for line in self if line.top_suggestion_id]
        return results[-1] if len(results) == 1 and isinstance(results[-1], dict) else True


class ReconRunSuggest(models.Model):
    _inherit = 'recon.run'

    suggestion_ids = fields.One2many('recon.suggestion', 'run_id', string='Suggestions')
    suggestion_count = fields.Integer(compute='_compute_suggestion_count', string='Suggestions to Review')
    safe_suggestion_count = fields.Integer(compute='_compute_suggestion_count', string='Safe Suggestions')

    @api.depends('suggestion_ids.state')
    def _compute_suggestion_count(self):
        for run in self:
            new = run.suggestion_ids.filtered(lambda s: s.state == 'new')
            run.suggestion_count = len(new)
            run.safe_suggestion_count = len(new.filtered(lambda s: s.safe and s.confidence == 'high'))

    def _reload_action(self, message):
        self.ensure_one()
        return {'type': 'ir.actions.client', 'tag': 'display_notification',
                'params': {'title': self.env._('Done'), 'message': message, 'type': 'success', 'sticky': False,
                           'next': {'type': 'ir.actions.act_window', 'res_model': 'recon.run', 'res_id': self.id,
                                    'view_mode': 'form', 'views': [(False, 'form')]}}}

    def action_apply_safe_suggestions(self):
        self.ensure_one()
        todo = self.suggestion_ids.filtered(lambda s: s.state == 'new' and s.safe and s.confidence == 'high')
        done_lines = set()
        for sug in todo:
            if sug.line_id.id in done_lines or sug.line_id.resolution != 'open':
                continue
            sug.action_apply()
            done_lines.add(sug.line_id.id)
        return self._reload_action(self.env._('%s line(s) explained from suggestions.', len(done_lines)))

    def action_open_suggestions(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_window', 'res_model': 'recon.suggestion', 'view_mode': 'list,form',
                'domain': [('run_id', '=', self.id)], 'context': {'search_default_new': 1},
                'name': self.env._('Suggestions: %s', self.name)}

    # ---------- the engine ----------
    def _suggest(self):
        self.ensure_one()
        self.suggestion_ids.unlink()
        try:
            Suggest = _Analyzer(self)
            Suggest.analyze()
        except Exception:
            _logger.exception('Suggestions failed for %s', self.name)


class _Analyzer:
    """Looks for causes; collects suggestion values, then creates them in one go."""

    def __init__(self, run):
        self.run = run
        self.env = run.env
        self.comparison = run.comparison_id
        self.sources = self.comparison._column_sources()
        self.vals = []
        self.reasons = {}
        self.lines = run.line_ids.filtered(lambda l: l.status != 'matched' and l.resolution == 'open')
        self.ctx = None

    def reason(self, code):
        if code not in self.reasons:
            self.reasons[code] = self.env.ref('prisma_reconcile.reason_%s' % code, raise_if_not_found=False)
        return self.reasons[code]

    def add(self, line, kind, title, action, amount=0.0, confidence='medium', detail=None, reason=None,
            res_model=None, res_ids=None, data=None, label=None):
        self.vals.append({
            'run_id': self.run.id, 'line_id': line.id if line else False, 'kind': kind, 'title': title[:250],
            'detail': detail, 'action': action, 'amount': amount, 'amount_abs': abs(amount), 'confidence': confidence,
            'reason_id': reason.id if reason else False, 'res_model': res_model, 'res_ids': res_ids, 'data': data,
            'action_label': label,
        })

    def tol(self, line):
        measure = self.comparison.primary_measure_id or self.comparison.measure_ids[:1]
        return max(measure.tolerance_abs or 0.0, 0.005)

    def analyze(self):
        if not self.lines or len(self.sources) < 2:
            return
        self.ctx = self.comparison._run_context((self.run.date_from, self.run.date_to), self.run.company_ids.ids)
        covered = set()
        self.check_sign()
        measure = self.comparison.primary_measure_id or self.comparison.measure_ids[:1]
        money = (measure.kind or 'amount') == 'amount'
        for line in self.lines:
            biggest = max(abs(line.base_value), abs(line.other_value))
            if money and 0 < abs(line.difference) <= 1.0 and biggest >= 10:
                self.add(line, 'rounding', self.env._('A difference of %s is rounding.', self.fmt(line.difference)),
                         'accept', line.difference, 'high', reason=self.reason('rounding'),
                         detail=self.env._('Differences of one unit or less come from rounding of taxes, currencies or '
                                           'quantities. Apply accepts it with the reason Rounding.'),
                         label=self.env._('Accept as rounding'))
                covered.add(line.id)
        self.check_moved(covered)
        if self.comparison.mode == 'match':
            self.check_unpaired(covered)
        self.check_ratio(covered)
        for line in self.lines:
            if line.id in covered:
                continue
            found = self.check_line(line)
            if not found:
                self.check_findings(line) or self.missing(line)
        if self.vals:
            self.env['recon.suggestion'].create(self.vals)

    @staticmethod
    def fmt(value):
        return '{:,.2f}'.format(value)

    # ----- run wide -----
    def check_sign(self):
        diffs = self.lines.filtered(lambda l: l.base_value and l.other_value)
        flipped = diffs.filtered(lambda l: abs(l.base_value + l.other_value) <= max(0.01, abs(l.base_value) * 0.0001))
        if len(flipped) >= 2 and len(flipped) >= 0.6 * len(diffs) and len(self.sources) == 2:
            source = self.sources[1]
            self.add(flipped[0], 'sign', self.env._('Side B shows the same amounts with the opposite sign on %s lines.', len(flipped)),
                     'flip', sum(flipped.mapped('difference')), 'high',
                     detail=self.env._('For example a payable balance is negative in the ledger while bills are positive. '
                                       'Apply reverses the sign of side "%s" and checks again.', source.name),
                     data={'source_id': source.id}, label=self.env._('Reverse the sign of side B'))
            for line in flipped:
                self.lines -= line

    def check_moved(self, covered):
        """Same amount missing on one line and extra on another: booked under the wrong key."""
        pool = [l for l in self.lines if l.id not in covered and abs(l.difference) > 0.01]
        used = set()
        for i, a in enumerate(pool):
            if a.id in used:
                continue
            best = None
            for b in pool[i + 1:]:
                if b.id in used or abs(a.difference + b.difference) > self.tol(a):
                    continue
                score = SequenceMatcher(None, _norm(a.name), _norm(b.name)).ratio()
                if not best or score > best[1]:
                    best = (b, score)
            if not best:
                continue
            b, score = best
            used.update({a.id, b.id})
            covered.update({a.id, b.id})
            self.moved_pair(a, b, score)

    def moved_pair(self, a, b, score):
        """a and b have opposite differences. Side B holds the amount under the wrong line."""
        # the line where side B has too much is where it was booked; the other one is where it belongs
        wrong, right = (a, b) if a.difference > 0 else (b, a)
        amount = abs(a.difference)
        other = self.sources[1]
        if score >= 0.85 or _norm(a.name) == _norm(b.name):
            # same thing written differently, typically a file code
            src_with_wrong = other if wrong.other_value and not wrong.base_value else self.sources[0]
            for line, partner in ((wrong, right), (right, wrong)):
                self.add(line, 'mapping',
                         self.env._('"%(a)s" and "%(b)s" look like the same thing written differently.', a=wrong.name, b=right.name),
                         'map', line.difference, 'high', reason=self.reason('mapping'),
                         detail=self.env._('Both lines have the same amount on opposite sides. Apply adds a value mapping so '
                                           '"%(a)s" counts as "%(b)s" from now on, then checks again.', a=wrong.key_text, b=right.key_text),
                         data={'from_value': wrong.key_text, 'to_value': right.key_text, 'source_id': src_with_wrong.id,
                               'key_id': self.comparison.key_ids[:1].id},
                         label=self.env._('Treat as the same'))
            return
        reclass = self.reclass_data(wrong, right, other)
        title = self.env._('%(amount)s is under "%(wrong)s" on side B but belongs to "%(right)s".',
                           amount=self.fmt(amount), wrong=wrong.name, right=right.name)
        detail = self.env._('Side B has %(amount)s too much on "%(wrong)s" and the same amount too little on "%(right)s". '
                            'It was probably booked to the wrong account or partner.', amount=self.fmt(amount),
                            wrong=wrong.name, right=right.name)
        reason = self.reason('account') if 'account' in (self.comparison.key_ids[:1].name or '').lower() else self.reason('partner')
        for line in (wrong, right):
            if reclass:
                self.add(line, 'moved', title, 'reclass', line.difference, 'medium', reason=reason,
                         detail=detail + ' ' + self.env._('Apply prepares a draft correction entry for you to check and post.'),
                         data=dict(reclass, amount=amount, other_line_ids=[(right if line == wrong else wrong).id]),
                         label=self.env._('Prepare correction entry'))
            else:
                self.add(line, 'moved', title, 'reason', line.difference, 'medium', reason=reason, detail=detail,
                         label=self.env._('Mark explained'))

    def check_unpaired(self, covered):
        """Transaction matching: an unpaired line on each side with the same amount is probably the same transaction."""
        only_a = [l for l in self.lines if l.status == 'only_base' and l.id not in covered]
        only_b = [l for l in self.lines if l.status == 'only_other' and l.id not in covered]
        for a in only_a:
            candidates = [b for b in only_b if b.id not in covered and abs(abs(a.base_value) - abs(b.other_value)) <= self.tol(a)]
            if not candidates:
                continue
            b = candidates[0]
            covered.update({a.id, b.id})
            title = self.env._('"%(a)s" on side A and "%(b)s" on side B have the same amount, %(amount)s: probably the same '
                               'transaction.', a=a.name, b=b.name, amount=self.fmt(abs(a.base_value)))
            detail = self.env._('The matching rules did not pair them, usually because the dates are too far apart or the '
                                'reference differs. Apply marks both lines as explained. To pair such lines automatically next '
                                'time, allow more days apart in the Matching Rules.')
            for line in (a, b):
                self.add(line, 'moved', title, 'reason', line.difference, 'medium', reason=self.reason('not_matched'),
                         detail=detail, label=self.env._('Mark both as the same'),
                         data={'other_line_ids': [(b if line == a else a).id]})

    def check_ratio(self, covered):
        """Every line differs by the same percentage: taxes or a currency rate included on one side."""
        lines = [l for l in self.lines if l.id not in covered and l.base_value and l.other_value and l.status == 'different']
        if len(lines) < 3:
            return
        ratios = [l.other_value / l.base_value for l in lines]
        first = ratios[0]
        if abs(first - 1) < 0.005 or any(abs(r - first) > 0.005 * abs(first) for r in ratios):
            return
        pct = (first - 1) * 100
        for line in lines:
            covered.add(line.id)
            self.add(line, 'moved',
                     self.env._('Side B is %(pct)s%% %(dir)s than side A on every line.', pct='{:.2f}'.format(abs(pct)),
                                dir=self.env._('higher') if pct > 0 else self.env._('lower')),
                     'reason', line.difference, 'medium', reason=self.reason('fx'),
                     detail=self.env._('The same percentage on every line usually means one side includes taxes or uses '
                                       'another currency rate. Change the Measure of one side (for example Untaxed amount) '
                                       'on the reconciliation form, or mark the lines explained.'),
                     label=self.env._('Mark explained'))

    def reclass_data(self, wrong, right, source):
        """Accounts and partners for a correction entry, when side B is journal items keyed by account or partner."""
        if source.source_type != 'model' or source.model_id.model != 'account.move.line':
            return None
        key_line = source.key_ids[:1]
        path = (key_line.path or '').split('.')[0]
        if path not in ('account_id', 'partner_id'):
            return None

        def ids(line):
            m = REF_RE.match(line.key_text or '')
            return int(m.group(2).split('+')[0]) if m else None
        w, r = ids(wrong), ids(right)
        if not (w and r):
            return None
        if path == 'account_id':
            return {'wrong': {'account_id': w}, 'right': {'account_id': r}}
        aml = self.env['account.move.line'].search([('partner_id', '=', w), ('parent_state', '=', 'posted')], limit=1,
                                                   order='date desc')
        if not aml:
            return None
        return {'wrong': {'account_id': aml.account_id.id, 'partner_id': w},
                'right': {'account_id': aml.account_id.id, 'partner_id': r}}

    # ----- per line -----
    def side_domain(self, source, line, dates='period', draft=False):
        """Records of one side for this line's key. dates: 'period', 'none' or a (lower, upper) tuple."""
        Model = self.env[source.model_id.model]
        raw = safe_eval(source.domain or '[]', source._eval_context(self.ctx))
        state_fields = [f for f in ('parent_state', 'state') if f in Model._fields]
        if draft:
            if not state_fields:
                return None
            replaced = False
            new_raw = []
            for t in raw:
                if isinstance(t, (list, tuple)) and len(t) == 3 and t[0] in ('state', 'parent_state'):
                    new_raw.append((t[0], '=', 'draft'))
                    replaced = True
                else:
                    new_raw.append(t)
            raw = new_raw
        domain = Domain(raw)
        if draft and not replaced:
            domain &= Domain(state_fields[0], '=', 'draft')
        if source.date_path and dates != 'none':
            fname = source.date_path.split('.')[0]
            if fname in Model._fields:
                if dates == 'period':
                    if self.run.date_to:
                        domain &= Domain(source.date_path, '<=', self.run.date_to)
                    if self.comparison.period_mode == 'period' and self.run.date_from:
                        domain &= Domain(source.date_path, '>=', self.run.date_from)
                else:
                    lower, upper = dates
                    domain &= Domain(source.date_path, '>=', lower) & Domain(source.date_path, '<=', upper)
        if source.company_path and self.ctx.get('company_ids') and source.company_path.split('.')[0] in Model._fields:
            domain &= Domain(source.company_path, 'in', self.ctx['company_ids'])
        if source.is_move_line:
            mdom = Domain.TRUE
            if source.account_ids:
                mdom &= Domain('account_id', 'in', source.account_ids.ids)
            codes = [c.strip() for c in (source.account_codes or '').split(',') if c.strip()]
            if codes:
                mdom &= Domain.OR([Domain('account_id.code', '=like', c + '%') for c in codes])
            types = [t.strip() for t in (source.account_type_filter or '').split(',') if t.strip()]
            if types:
                mdom &= Domain('account_id.account_type', 'in', types)
            if source.journal_ids:
                mdom &= Domain('journal_id', 'in', source.journal_ids.ids)
            if source.posted_only and not draft:
                mdom &= Domain('parent_state', '=', 'posted')
            domain &= mdom
        key_line = source.key_ids[:1]
        if key_line and key_line.path and self.comparison.mode != 'total':
            m = REF_RE.match(line.key_text or '')
            if m:
                ids = [int(x) for x in m.group(2).split('+')]
                domain &= Domain(key_line.path, 'in', ids)
            elif line.key_text:
                domain &= Domain(key_line.path, '=', line.key_text)
            else:
                return None
        return domain

    def amount_of(self, source, records):
        mline = source.measure_ids[:1]
        if not mline or not mline.path or mline.expression:
            return None
        try:
            values = records.mapped(mline.path)
        except Exception:
            return None
        total = sum(v for v in values if isinstance(v, (int, float)))
        return total * (mline.factor or 1.0)

    def check_line(self, line):
        for idx, source in enumerate(self.sources[:2]):
            if source.source_type == 'model' and source.model_id.model in INVOICEABLE and source.model_id.model in self.env:
                if self.check_to_invoice(line, source, idx):
                    return True
        found = False
        for idx, source in enumerate(self.sources[:2]):
            if source.source_type != 'model' or source.model_id.model not in self.env:
                continue
            # side A records missing would make diff positive, side B missing negative
            needed = -line.difference if idx == 1 else line.difference
            found |= self.check_draft(line, source, needed)
            if not found and source.date_path and self.run.date_to:
                found |= self.check_timing(line, source, needed)
            if not found:
                found |= self.check_duplicate(line, source, idx)
        if not found:
            for idx, source in enumerate(self.sources[:2]):
                if source.source_type == 'model' and source.model_id.model in self.env:
                    if self.check_composition(line, source, idx):
                        return True
        return found

    def check_to_invoice(self, line, source, idx):
        """Delivered or received but not invoiced yet: offer to create the draft invoices or bills."""
        model = source.model_id.model
        domain = self.side_domain(source, line, dates='none' if model.endswith('.line') else 'period')
        if domain is None:
            return False
        Model = self.env[model]
        records = Model.search(domain, limit=500)
        lines = records if model.endswith('.line') else records.mapped('order_line')
        done_field = 'qty_received' if model.startswith('purchase') else 'qty_delivered'

        def gap(l):
            return max((getattr(l, done_field, 0.0) or 0.0) - (l.qty_invoiced or 0.0), 0.0)
        lines = lines.filtered(lambda l: (l.qty_to_invoice or gap(l)) and getattr(l, 'display_type', False) in (False, None))
        if not lines:
            return False
        def value(qty_of, as_qty):
            if as_qty:
                return sum(qty_of(l) for l in lines)
            return sum(qty_of(l) * l.price_unit * (1 - (getattr(l, 'discount', 0.0) or 0.0) / 100.0) for l in lines)
        target = abs(line.difference)
        quality, open_value = None, 0.0
        candidates = [value(f, q) for q in (True, False) for f in (lambda l: l.qty_to_invoice, gap)]
        for candidate in candidates:
            if not candidate:
                continue
            if abs(candidate - target) <= max(self.tol(line), target * 0.01):
                quality, open_value = 'high', candidate
                break
            if not quality and target * 0.3 <= candidate <= target * 1.01:
                quality, open_value = 'medium', candidate
        if not quality:
            return False
        purchase = model.startswith('purchase')
        orders = lines.mapped('order_id')
        self.add(line, 'finding',
                 self.env._('%(n)s order(s) are %(what)s but not invoiced yet: %(amount)s still to %(verb)s.',
                            n=len(orders), what=self.env._('received') if purchase else self.env._('delivered or ordered'),
                            amount=self.fmt(open_value), verb=self.env._('bill') if purchase else self.env._('invoice')),
                 'invoice', open_value, quality, reason=self.reason('timing'),
                 detail=self.env._('Apply creates the draft %(doc)s for these orders. Check and confirm them, then check again.',
                                   doc=self.env._('vendor bills') if purchase else self.env._('customer invoices')),
                 res_model=orders._name, res_ids=orders.ids,
                 label=self.env._('Create the draft bills') if purchase else self.env._('Create the draft invoices'))
        return True

    GROUP_FIELDS = ('journal_id', 'move_type', 'move_id.move_type', 'invoice_status', 'order_id.invoice_status',
                    'payment_state', 'move_id.payment_state', 'state', 'parent_state', 'account_id', 'account_id.account_type',
                    'product_id.type', 'picking_type_id', 'location_id', 'location_dest_id', 'currency_id', 'company_id',
                    'partner_id', 'product_id')

    def check_composition(self, line, source, idx):
        """The records behind the line split by journal, type, status...: one group equals the difference."""
        domain = self.side_domain(source, line)
        if domain is None:
            return False
        Model = self.env[source.model_id.model]
        records = Model.search(domain, limit=2000)
        mline = source.measure_ids[:1]
        if len(records) < 2 or not mline.path or mline.expression:
            return False
        try:
            amounts = dict(zip(records.ids, records.mapped(mline.path)))
        except Exception:
            return False
        factor = mline.factor or 1.0
        key_path = (source.key_ids[:1].path or '')
        # extra records on side B raise the difference, extra records on side A lower it
        needed = line.difference if idx == 1 else -line.difference
        if not needed:
            return False
        for path in self.GROUP_FIELDS:
            if path.split('.')[0] not in Model._fields or path == key_path or path.split('.')[0] == key_path.split('.')[0]:
                continue
            groups = defaultdict(list)
            labels = {}
            try:
                for rec in records:
                    value = rec.mapped(path) if '.' in path else rec[path]
                    if isinstance(value, models.BaseModel):
                        key = tuple(value.ids)
                        labels[key] = ', '.join(value.mapped('display_name')) or self.env._('empty')
                    else:
                        key = value if not isinstance(value, list) else tuple(value)
                        field = Model._fields.get(path) if '.' not in path else None
                        if field is not None and field.type == 'selection':
                            labels[key] = dict(field._description_selection(self.env)).get(value, value) or self.env._('empty')
                        else:
                            labels[key] = str(value) if value not in (False, None) else self.env._('empty')
                    groups[key].append(rec.id)
            except Exception:
                continue
            if len(groups) < 2:
                continue
            for key, ids in groups.items():
                total = sum(v for v in (amounts[i] for i in ids) if isinstance(v, (int, float))) * factor
                if total and abs(total - needed) <= self.tol(line):
                    label = Model._fields[path.split('.')[0]].string if '.' not in path else \
                        self._path_string(Model, path)
                    side, other = ('B', 'A') if idx == 1 else ('A', 'B')
                    self.add(line, 'finding',
                             self.env._('The difference is exactly the records on side %(side)s where %(field)s is "%(value)s" '
                                        '(%(n)s record(s), %(amount)s).', side=side, field=label, value=labels[key],
                                        n=len(ids), amount=self.fmt(total)),
                             'reason', total, 'high',
                             detail=self.env._('Side %(other)s does not count these records, or counts them in another way. '
                                               'Open them with the eye button. If they belong on side %(side)s only, mark the '
                                               'line explained; otherwise change the filter of one side.', other=other, side=side),
                             res_model=Model._name, res_ids=ids, label=self.env._('Mark explained'))
                    return True
        return False

    def _path_string(self, Model, path):
        names = []
        for part in path.split('.'):
            field = Model._fields.get(part)
            if not field:
                return path
            names.append(field.string)
            if field.relational:
                Model = self.env[field.comodel_name]
        return ' > '.join(names)

    def match_quality(self, needed, amount, line):
        if amount is None or not amount:
            return None
        if abs(needed - amount) <= self.tol(line):
            return 'high'
        if needed and amount / needed > 0.5 and abs(amount) < abs(needed) * 1.0001:
            return 'medium'
        return None

    def check_draft(self, line, source, needed):
        domain = self.side_domain(source, line, draft=True)
        if domain is None:
            return False
        Model = self.env[source.model_id.model]
        records = Model.search(domain, limit=200)
        if not records:
            return False
        amount = self.amount_of(source, records)
        quality = self.match_quality(needed, amount, line)
        if not quality:
            return False
        postable = source.model_id.model in ('account.move', 'account.move.line')
        side = 'A' if source == self.sources[0] else 'B'
        self.add(line, 'draft',
                 self.env._('%(n)s draft document(s) on side %(side)s add up to %(amount)s.', n=len(records), side=side,
                            amount=self.fmt(amount)),
                 'post' if postable else 'open', amount, quality, reason=self.reason('draft'),
                 detail=self.env._('They match this line but are not posted, so they are not counted yet. %s',
                                   self.env._('Apply posts them and checks again.') if postable else
                                   self.env._('Open them to confirm or cancel them.')),
                 res_model=Model._name, res_ids=records.ids,
                 label=self.env._('Post the drafts') if postable else self.env._('Show the drafts'))
        return True

    def check_timing(self, line, source, needed):
        end, start = self.run.date_to, self.run.date_from
        windows = [((end + timedelta(days=1)), end + timedelta(days=WINDOW_DAYS), 'after')]
        if self.comparison.period_mode == 'period' and start:
            windows.append((start - timedelta(days=WINDOW_DAYS), start - timedelta(days=1), 'before'))
        Model = self.env[source.model_id.model]
        side = 'A' if source == self.sources[0] else 'B'
        for lower, upper, where in windows:
            domain = self.side_domain(source, line, dates=(lower, upper))
            if domain is None:
                return False
            records = Model.search(domain, limit=200)
            if not records:
                continue
            amount = self.amount_of(source, records)
            # records outside the period that the other side counts inside: adding them closes the gap
            quality = self.match_quality(needed, amount, line)
            if not quality:
                continue
            dates = sorted(records.mapped(source.date_path.split('.')[0]))
            text = self.env._('%(n)s record(s) on side %(side)s dated just %(where)s the period (%(first)s) add up to %(amount)s.',
                              n=len(records), side=side, where=self.env._('after') if where == 'after' else self.env._('before'),
                              first=fields.Date.to_string(dates[0]) if dates and hasattr(dates[0], 'year') else '',
                              amount=self.fmt(amount))
            self.add(line, 'timing', text, 'reason', amount, quality, reason=self.reason('timing'),
                     detail=self.env._('The two sides record the same thing on different dates, so it falls in another '
                                       'period on one side. It clears by itself. Apply marks the line as a timing difference.'),
                     res_model=Model._name, res_ids=records.ids, label=self.env._('Mark as timing difference'))
            return True
        return False

    def check_duplicate(self, line, source, idx):
        domain = self.side_domain(source, line)
        if domain is None:
            return False
        Model = self.env[source.model_id.model]
        records = Model.search(domain, limit=300)
        mline = source.measure_ids[:1]
        if len(records) < 2 or not mline.path or mline.expression or '.' in mline.path:
            return False
        groups = defaultdict(lambda: Model.browse())
        partner = 'partner_id' if 'partner_id' in Model._fields else None
        ref = next((f for f in ('ref', 'payment_reference', 'name') if f in Model._fields), None)
        dfield = (source.date_path or '').split('.')[0]
        for rec in records:
            amount = rec[mline.path]
            if not amount:
                continue
            key = (round(amount, 2), rec[partner].id if partner else None, rec[ref] if ref else None,
                   rec[dfield] if dfield in Model._fields else None)
            groups[key] |= rec
        extra = Model.browse()
        total = 0.0
        for key, group in groups.items():
            if len(group) > 1:
                extra |= group
                total += key[0] * (len(group) - 1) * (mline.factor or 1.0)
        if not extra:
            return False
        # duplicates on a side make that side too high
        needed = line.difference if idx == 1 else -line.difference
        quality = self.match_quality(needed, total, line)
        if not quality:
            return False
        side = 'A' if idx == 0 else 'B'
        self.add(line, 'duplicate',
                 self.env._('Side %(side)s seems to have a document entered twice, %(amount)s extra.', side=side,
                            amount=self.fmt(total)),
                 'open', total, 'medium' if quality == 'high' else 'low', reason=self.reason('duplicate'),
                 detail=self.env._('Records with the same amount, partner, reference and date. Open them and cancel '
                                   'or reverse the extra one if it is a real duplicate.'),
                 res_model=Model._name, res_ids=extra.ids, label=self.env._('Show the duplicates'))
        return True

    def check_findings(self, line):
        findings = self.run.finding_ids.filtered(lambda f: f.line_id == line and f.count)
        if not findings:
            return False
        for f in findings:
            self.add(line, 'finding',
                     self.env._('%(check)s: %(n)s record(s), %(amount)s.', check=f.explainer_id.name or self.env._('Check'),
                                n=f.count, amount=self.fmt(f.amount)),
                     'reason', f.amount, 'high' if f.explains else 'low', reason=f.reason_id,
                     detail=f.help_text or f.note, res_model=f.res_model, res_ids=f.res_ids,
                     label=self.env._('Mark explained'))
        return True

    def missing(self, line):
        side, other = ('A', 'B') if line.status == 'only_base' else ('B', 'A')
        if line.status in ('only_base', 'only_other'):
            missing_side = self.sources[1] if line.status == 'only_base' else self.sources[0]
            present_side = self.sources[0] if line.status == 'only_base' else self.sources[1]
            ledger_missing = missing_side.source_type == 'model' and missing_side.model_id.model == 'account.move.line'
            if ledger_missing:
                title = self.env._('"%(name)s" is on side %(side)s but not in the accounting (side %(other)s).',
                                   name=line.name, side=side, other=other)
                action = 'adjust'
            elif missing_side.source_type == 'model' and present_side.source_type != 'model':
                title = self.env._('"%(name)s" is in %(present)s but not in Odoo (side %(other)s). Record it in Odoo, or check '
                                   'the filter of side %(other)s.', name=line.name, present=present_side.name, other=other)
                action = 'open'
            elif present_side.source_type == 'model' and missing_side.source_type != 'model':
                title = self.env._('"%(name)s" is in Odoo but not in %(missing)s. Check that it is real; if not, cancel or '
                                   'reverse it.', name=line.name, missing=missing_side.name)
                action = 'open'
            else:
                title = self.env._('"%(name)s" is only on side %(side)s; side %(other)s has nothing for it.',
                                   name=line.name, side=side, other=other)
                action = 'open'
        else:
            title = self.env._('No automatic cause found for %s. Compare the records of both sides.', self.fmt(line.difference))
            action = 'open'
        self.add(line, 'missing', title, action, line.difference, 'low',
                 reason=self.reason('missing'),
                 detail=self.env._('Open the records with A and B. If one side is right and the other is missing an entry, '
                                   'create an adjustment entry for the difference.'),
                 label=self.env._('Create an adjustment') if action == 'adjust' else self.env._('Show the records'))
