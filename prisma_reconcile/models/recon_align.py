"""Record alignment: which records of side A belong with which records of side B.

A difference between two totals is always made of records: one booked twice, one
missing, one with another amount, one dated in the next month. After every check
the records of each group that does not agree are fetched from both sides and
paired up, so the result shows those records and what differs between them.
Certain pairs are aligned by themselves, the others wait for approval, and any
record can be paired by hand. Approved and rejected pairs are remembered.
"""
import itertools
import logging
import re
from collections import defaultdict
from datetime import date, datetime
from difflib import SequenceMatcher

from odoo import api, fields, models
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)

NUMBER_RE = re.compile(r'\d{3,}')
STATES = [
    ('auto', 'Aligned'),
    ('proposed', 'To Review'),
    ('approved', 'Approved'),
    ('rejected', 'Rejected'),
    ('unpaired', 'No Match Found'),
]
STATE_RANK = {'proposed': 0, 'unpaired': 1, 'approved': 2, 'auto': 3, 'rejected': 4}
CONFIDENCE = [('high', 'Very Likely'), ('medium', 'Likely'), ('low', 'Possible')]
AUTO_SCORE = 90      # certain: aligned without asking
PROPOSE_SCORE = 35   # below this two records are not offered as a pair
MAX_PAIRS = 250000   # pairs scored in one group before narrowing by amount


def _norm_ref(text):
    return re.sub(r'[\s\-_/.#:]+', '', (text or '').lower())


def _as_date(value):
    if isinstance(value, datetime):
        return value.date()
    return value if isinstance(value, date) else None


class ReconAlignment(models.Model):
    _name = 'recon.alignment'
    _description = 'Aligned Records'
    _order = 'run_id, state_rank, line_id, score desc, id'
    _rec_name = 'name'

    run_id = fields.Many2one('recon.run', required=True, ondelete='cascade', index=True, string='Result')
    line_id = fields.Many2one('recon.run.line', ondelete='cascade', index=True, string='Group',
                              help='The line of the result these records belong to.')
    comparison_id = fields.Many2one(related='run_id.comparison_id', store=True, index=True, string='Reconciliation')
    other_source_id = fields.Many2one('recon.source', ondelete='cascade', string='Compared Source')
    name = fields.Char(compute='_compute_name', store=True)
    state = fields.Selection(STATES, required=True, default='proposed', index=True, string='Status',
                             help='Aligned: certain, paired by itself. To Review: a likely pair waiting for you. '
                                  'Approved or Rejected: your decision, remembered for the next checks. '
                                  'No Match Found: a record with no partner on the other side.')
    state_rank = fields.Integer(compute='_compute_state_rank', store=True)
    side = fields.Selection([('a', 'Only in A'), ('b', 'Only in B'), ('both', 'Both Sides')], default='both',
                            required=True, string='Where')
    kind = fields.Selection([('one_one', 'One to One'), ('many_one', 'Several A for One B'),
                             ('one_many', 'One A for Several B'), ('many_many', 'Several on Both Sides')],
                            default='one_one', string='Pairing',
        help='How many records each side has in this pair: an invoice against its lines is One A for Several B.')
    score = fields.Integer(help='How well the records fit together, out of 100.')
    confidence = fields.Selection(CONFIDENCE, string='How Sure',
                                  help='Very Likely: amount and reference or date agree. Likely: most details agree. '
                                       'Possible: a few details agree; check it yourself.')
    item_ids = fields.One2many('recon.alignment.item', 'alignment_id', string='Records')
    a_item_ids = fields.One2many('recon.alignment.item', 'alignment_id', domain=[('side', '=', 'a')], string='Side A')
    b_item_ids = fields.One2many('recon.alignment.item', 'alignment_id', domain=[('side', '=', 'b')], string='Side B')
    a_label = fields.Char(string='Record A', help='The record or records of side A.')
    b_label = fields.Char(string='Record B', help='The record or records of side B.')
    a_amount = fields.Float(string='Amount A')
    b_amount = fields.Float(string='Amount B')
    difference = fields.Float(string='Difference (B - A)',
        help='Amount B minus amount A. Zero when the records agree.')
    a_date = fields.Date(string='Date A')
    b_date = fields.Date(string='Date B')
    what_differs = fields.Char(string='What Differs',
                               help='Each detail that is not the same on both sides, such as the amount or the date.')
    reasons = fields.Char(string='Why Paired', help='The details that agree and made these records a pair.')
    remembered = fields.Boolean(string='Decided Earlier', help='Approved or rejected on an earlier check.')
    decided_by_id = fields.Many2one('res.users', string='Decided By', readonly=True,
        help='Who approved or rejected this pair.')
    can_reconcile = fields.Boolean(compute='_compute_can_reconcile', string='Can Be Reconciled in Odoo')

    @api.depends('line_id.name', 'a_label', 'b_label')
    def _compute_name(self):
        for al in self:
            al.name = ' ↔ '.join(x for x in (al.a_label, al.b_label) if x) or (al.line_id.name or '')

    @api.depends('state')
    def _compute_state_rank(self):
        for al in self:
            al.state_rank = STATE_RANK.get(al.state, 9)

    @api.depends('item_ids.res_model', 'item_ids.res_id', 'side', 'state')
    def _compute_can_reconcile(self):
        for al in self:
            al.can_reconcile = bool(al.side == 'both' and al.state != 'rejected' and al._move_lines_to_reconcile())

    # ---------- reading the records ----------
    def _move_lines_to_reconcile(self):
        """Journal items of both sides that Odoo can reconcile together, else empty."""
        self.ensure_one()
        if 'account.move.line' not in self.env:
            return False
        items = self.item_ids
        if not items or any(i.res_model != 'account.move.line' or not i.res_id for i in items):
            return False
        lines = self.env['account.move.line'].browse(items.mapped('res_id')).exists()
        if len(lines) < 2 or len(lines.account_id) != 1 or not lines.account_id.reconcile:
            return False
        if any(lines.mapped('reconciled')) or any(m.state != 'posted' for m in lines.move_id):
            return False
        if not lines.company_id.currency_id.is_zero(sum(lines.mapped('amount_residual'))):
            return False
        return lines

    # ---------- buttons ----------
    def _decide(self, state):
        Memory = self.env['recon.alignment.memory']
        for al in self:
            if al.side != 'both':
                continue
            al.write({'state': state, 'decided_by_id': self.env.uid})
            Memory._remember(al, state)
        self.mapped('line_id')._refresh_record_summary()

    def action_approve(self):
        self._decide('approved')
        return True

    def action_reject(self):
        rejected = self.filtered(lambda a: a.side == 'both')
        rejected._decide('rejected')
        # The records are free again: show each one on its own.
        for al in rejected:
            for side in ('a', 'b'):
                items = al.item_ids.filtered(lambda i, s=side: i.side == s)
                if items:
                    alone = al.copy({'state': 'unpaired', 'side': side, 'score': 0, 'confidence': False,
                                     'remembered': False, 'reasons': False,
                                     'what_differs': self.env._('Only in A') if side == 'a' else self.env._('Only in B')})
                    alone.item_ids.unlink()
                    items.copy({'alignment_id': alone.id})
                    alone._totals()
        return True

    def action_approve_likely(self):
        """Approve every Very Likely pair of the same results."""
        todo = self.search([('run_id', 'in', self.mapped('run_id').ids), ('state', '=', 'proposed'),
                            ('confidence', '=', 'high')])
        todo.action_approve()
        return True

    def action_choose(self):
        """Pick the record of the other side by hand, from ranked candidates."""
        self.ensure_one()
        wizard = self.env['recon.align.choose'].create({'alignment_id': self.id})
        wizard._fill_candidates()
        return {'type': 'ir.actions.act_window', 'res_model': 'recon.align.choose', 'res_id': wizard.id,
                'view_mode': 'form', 'target': 'new', 'name': self.env._('Find a Match')}

    def action_open_records(self):
        self.ensure_one()
        return self.item_ids._open()

    def action_reconcile(self):
        """Reconcile the journal items of both sides in Odoo, as the Reconcile button does."""
        self.ensure_one()
        lines = self._move_lines_to_reconcile()
        if not lines:
            raise UserError(self.env._('These records cannot be reconciled in Odoo: both sides must be posted, '
                                       'unreconciled journal items of one reconcilable account that add up to zero.'))
        lines.reconcile()
        self._decide('approved')
        self.run_id.message_post(body=self.env._('Reconciled in Odoo: %s', self.name))
        return True

    # ---------- figures ----------
    def _totals(self):
        for al in self:
            a = al.item_ids.filtered(lambda i: i.side == 'a')
            b = al.item_ids.filtered(lambda i: i.side == 'b')
            al.write({
                'a_amount': sum(a.mapped('amount')), 'b_amount': sum(b.mapped('amount')),
                'difference': sum(b.mapped('amount')) - sum(a.mapped('amount')),
                'a_date': min(a.filtered('date').mapped('date'), default=False),
                'b_date': min(b.filtered('date').mapped('date'), default=False),
                'a_label': _label(a), 'b_label': _label(b),
            })


def _label(items):
    if not items:
        return False
    first = items[0]
    text = first.reference or first.description or ''
    if len(items) > 1:
        return '%s + %s more' % (text, len(items) - 1)
    return text


class ReconAlignmentItem(models.Model):
    _name = 'recon.alignment.item'
    _description = 'Aligned Record'
    _order = 'alignment_id, side, date, id'

    alignment_id = fields.Many2one('recon.alignment', required=True, ondelete='cascade', index=True)
    side = fields.Selection([('a', 'A'), ('b', 'B')], required=True)
    source_id = fields.Many2one('recon.source', ondelete='cascade', string='Source')
    res_model = fields.Char(string='Model')
    res_id = fields.Integer(string='Record ID')
    file_row = fields.Integer(string='File Row')
    signature = fields.Char(index=True, help='Identifies the record on the next checks.')
    reference = fields.Char()
    description = fields.Char()
    date = fields.Date()
    partner = fields.Char()
    product = fields.Char()
    amount = fields.Float()
    quantity = fields.Float()
    group_label = fields.Char(string='Group',
        help='The line of the result this record belongs to.')

    def _open(self):
        records = self.filtered(lambda i: i.res_model and i.res_id)
        if not records:
            rows = ', '.join(str(r) for r in self.mapped('file_row') if r)
            raise UserError(self.env._('These records come from a file (rows %s) and cannot be opened in Odoo.', rows or '?'))
        model = records[0].res_model
        ids = records.filtered(lambda i: i.res_model == model).mapped('res_id')
        if len(ids) == 1:
            return {'type': 'ir.actions.act_window', 'res_model': model, 'res_id': ids[0], 'view_mode': 'form',
                    'views': [(False, 'form')], 'target': 'current'}
        return {'type': 'ir.actions.act_window', 'res_model': model, 'name': self.env._('Records'),
                'domain': [('id', 'in', ids)], 'view_mode': 'list,form', 'views': [(False, 'list'), (False, 'form')]}

    def action_open(self):
        return self._open()


class ReconAlignmentMemory(models.Model):
    """Pairs decided by a person, applied again on the next checks."""
    _name = 'recon.alignment.memory'
    _description = 'Remembered Pair'
    _order = 'id desc'

    comparison_id = fields.Many2one('recon.comparison', required=True, ondelete='cascade', index=True)
    a_signature = fields.Char(required=True, index=True)
    b_signature = fields.Char(required=True, index=True)
    state = fields.Selection([('approved', 'Approved'), ('rejected', 'Rejected')], required=True)
    label = fields.Char()
    user_id = fields.Many2one('res.users', default=lambda self: self.env.user)

    @api.model
    def _remember(self, alignment, state):
        a = '|'.join(sorted(alignment.item_ids.filtered(lambda i: i.side == 'a').mapped('signature')))
        b = '|'.join(sorted(alignment.item_ids.filtered(lambda i: i.side == 'b').mapped('signature')))
        if not a or not b:
            return
        old = self.search([('comparison_id', '=', alignment.comparison_id.id), ('a_signature', '=', a),
                           ('b_signature', '=', b)])
        old.unlink()
        self.create({'comparison_id': alignment.comparison_id.id, 'a_signature': a, 'b_signature': b,
                     'state': state, 'label': alignment.name})


# ---------------------------------------------------------------------------
# The aligner
# ---------------------------------------------------------------------------
class _Aligner:
    def __init__(self, run):
        self.run = run
        self.env = run.env
        self.comparison = run.comparison_id
        primary = self.comparison.primary_measure_id or self.comparison.measure_ids[:1]
        self.primary = primary
        self.quantity = self.comparison.measure_ids.filtered(lambda m: m.kind == 'quantity' and m != primary)[:1]
        digits = max(primary.digits, 0) if primary else 2
        self.tolerance = max((primary.tolerance_abs if primary else 0.0) or 0.0, 0.5 * 10 ** -digits)
        memory = self.env['recon.alignment.memory'].search([('comparison_id', '=', self.comparison.id)])
        self.approved = {(m.a_signature, m.b_signature) for m in memory if m.state == 'approved'}
        self.rejected = {(m.a_signature, m.b_signature) for m in memory if m.state == 'rejected'}

    # ----- records -----
    def items_by_group(self, lines):
        """{line: ([A items], [B items])} for the lines that do not agree."""
        comparison = self.comparison
        sources = comparison._column_sources().filtered(lambda s: s.source_type != 'constant')
        if len(sources) < 2:
            return {}
        base, other = sources[0], sources[1]
        if comparison.mode == 'match':
            return self._items_of_match_lines(lines, base)
        ctx = comparison._run_context((self.run.date_from, self.run.date_to), self.run.company_ids.ids)
        record_ctx = dict(ctx, mode='match')
        mappings = comparison._mappings()
        rates = comparison._currency_rates(ctx)
        limit = comparison.align_limit or 5000
        by_key = {line.key_text or '': line for line in lines}
        groups = {line: ([], []) for line in lines}
        for src in comparison.source_ids.sorted(lambda s: (s.sequence, s.id)):
            if src.source_type == 'constant':
                continue
            target = src.merge_into_id if src.merge_into_id in sources else src
            if target not in (base, other):
                continue
            rows = src._fetch(record_ctx)
            if len(rows) > limit:
                raise UserError(self.env._(
                    '"%(s)s" has %(n)s records, more than the %(l)s that are aligned at once. Raise Records to Align '
                    'on the reconciliation, or narrow its filter.', s=src.name, n=len(rows), l=limit))
            for row in rows:
                ktuple = comparison._normalize_key(src, row, ctx, mappings) if ctx['mode'] != 'total' else ()
                line = by_key.get('\x1f'.join(ktuple))
                if line is None:
                    continue
                values = comparison._convert_row(src, row, ctx, rates)
                item = self._item(src, row, values, line)
                groups[line][0 if target == base else 1].append(item)
        return groups

    def _items_of_match_lines(self, lines, base):
        everything = ([], [])
        line = lines[:1]
        for ln in lines.filtered(lambda l: l.status in ('only_base', 'only_other')):
            for row in ln.row_ids:
                item = {
                    'source_id': row.source_id.id, 'res_model': row.res_model, 'res_id': row.res_id,
                    'file_row': row.file_row, 'reference': row.reference or '', 'description': row.description or '',
                    'date': row.date, 'amount': row.amount, 'quantity': 0.0, 'partner': '', 'product': '',
                    'group_label': row.key_label or '', 'line': ln,
                }
                self._enrich(item)
                item['signature'] = self._signature(item)
                everything[0 if row.source_id == base else 1].append(item)
        return {line: everything} if line else {}

    def _item(self, src, row, values, line):
        ids = row.get('ids') or []
        drill = row.get('drill') or {}
        item = {
            'source_id': src.id, 'res_model': drill.get('model') if ids else False, 'res_id': ids[0] if ids else 0,
            'file_row': (row.get('file_rows') or [0])[0], 'reference': (row.get('reference') or '')[:250],
            'description': (row.get('description') or '')[:250], 'date': _as_date(row.get('date')),
            'amount': values.get(self.primary.id, 0.0) if self.primary else 0.0,
            'quantity': values.get(self.quantity.id, 0.0) if self.quantity else 0.0,
            'partner': '', 'product': '', 'group_label': line.name or '', 'line': line,
        }
        self._enrich(item)
        if not item['description'] and not item['reference']:
            item['description'] = (src.name + ': ' + (line.name or ''))[:250]  # a file row with only a key
        item['signature'] = self._signature(item)
        return item

    def _enrich(self, item):
        """Partner, product and a reference from the Odoo record, when the source has none."""
        model, res_id = item.get('res_model'), item.get('res_id')
        if not (model and res_id and model in self.env):
            return
        record = self.env[model].browse(res_id).exists()
        if not record:
            return
        if 'partner_id' in record._fields and record.partner_id:
            item['partner'] = record.partner_id.commercial_partner_id.display_name or ''
        if 'product_id' in record._fields and record.product_id:
            item['product'] = record.product_id.display_name or ''
        if not item['reference']:
            for name in ('ref', 'payment_ref', 'move_name', 'name', 'reference', 'origin'):
                if name in record._fields and isinstance(record[name], str) and record[name]:
                    item['reference'] = record[name][:250]
                    break
        if not item['description']:
            item['description'] = (record.display_name or '')[:250]

    @staticmethod
    def _signature(item):
        if item.get('res_model') and item.get('res_id'):
            return '%s,%s' % (item['res_model'], item['res_id'])
        # '|' joins the records of one side in the memory, so it never appears inside one.
        clean = lambda text: (text or '').replace('|', '/')
        return 'row:%s~%s~%.2f~%s' % (clean(item.get('reference')), item.get('date') or '',
                                       item.get('amount') or 0.0, clean(item.get('description'))[:60])

    # ----- scoring -----
    def score(self, a, b):
        """(score out of 100, what agrees, what differs).

        Two kinds of evidence: identity (reference, description, partner, product, date,
        quantity) says whether the records are the same thing; the amount says whether
        they agree. The same invoice with another amount is a sure pair that differs."""
        env = self.env
        points, possible, agree, differ = 0.0, 0.0, [], []
        same_ref = same_text = False
        identity = 0
        amount_a, amount_b = a['amount'], b['amount']
        gap = amount_b - amount_a
        possible += 30
        if abs(gap) <= self.tolerance:
            points += 30
            agree.append(env._('same amount'))
        else:
            base = max(abs(amount_a), abs(amount_b), 1e-9)
            share = abs(gap) / base
            points += 24 if share <= 0.01 else 18 if share <= 0.05 else 8 if share <= 0.2 else 0
            if amount_a and amount_b and abs(amount_a + amount_b) <= self.tolerance:
                differ.append(env._('opposite sign: one side records it as debit, the other as credit'))
            elif amount_a and amount_b and (amount_a > 0) != (amount_b > 0) and abs(amount_a + amount_b) < 0.2 * base:
                differ.append(env._('amount %(a)s vs %(b)s: the sign looks reversed, and with it reversed the gap is %(g)s',
                                    a=_fmt(amount_a), b=_fmt(amount_b), g=_fmt(abs(amount_a + amount_b))))
            else:
                differ.append(env._('amount %(a)s vs %(b)s (%(d)s)', a=_fmt(amount_a), b=_fmt(amount_b),
                                    d=('+' if gap > 0 else '') + _fmt(gap)) + _typing_hint(env, amount_a, amount_b))
        ref_a, ref_b = _norm_ref(a['reference']), _norm_ref(b['reference'])
        if ref_a and ref_b:
            possible += 35
            ratio = 1.0 if ref_a == ref_b else SequenceMatcher(None, ref_a, ref_b).ratio()
            numbers = set(NUMBER_RE.findall(ref_a)) & set(NUMBER_RE.findall(ref_b))
            if ratio >= 0.95:
                points += 35
                same_ref = True
                agree.append(env._('same reference'))
            elif ratio >= 0.75 or numbers or (min(len(ref_a), len(ref_b)) >= 4 and (ref_a in ref_b or ref_b in ref_a)):
                points += 22
                identity += 1
                agree.append(env._('similar reference'))
                differ.append(env._('reference %(a)s vs %(b)s', a=a['reference'], b=b['reference']))
            else:
                differ.append(env._('reference %(a)s vs %(b)s', a=a['reference'], b=b['reference']))
        text_a, text_b = (a['description'] or '').strip().lower(), (b['description'] or '').strip().lower()
        if text_a and text_b and not same_ref:
            possible += 20
            ratio = 1.0 if text_a == text_b else SequenceMatcher(None, text_a, text_b).ratio()
            if ratio >= 0.95:
                points += 20
                same_text = True
                agree.append(env._('same description'))
            elif ratio >= 0.75:
                points += 12
                identity += 1
                agree.append(env._('similar description'))
        if a['date'] and b['date']:
            possible += 15
            days = (b['date'] - a['date']).days
            if days == 0:
                points += 15
                identity += 1
                agree.append(env._('same date'))
            else:
                points += 10 if abs(days) <= 3 else 5 if abs(days) <= 10 else 0
                differ.append(env._('date %(d)s days %(w)s', d=abs(days), w=env._('later') if days > 0 else env._('earlier')))
        for field, label in (('partner', env._('partner')), ('product', env._('product'))):
            if a[field] and b[field]:
                possible += 15
                if a[field] == b[field]:
                    points += 15
                    identity += 1
                    agree.append(env._('same %s', label))
                else:
                    identity -= 2
                    differ.append('%s %s vs %s' % (label, a[field], b[field]))
        if self.quantity and (a['quantity'] or b['quantity']):
            possible += 10
            if abs(a['quantity'] - b['quantity']) < 1e-6:
                points += 10
                agree.append(env._('same quantity'))
            else:
                differ.append(env._('quantity %(a)s vs %(b)s', a=_fmt(a['quantity']), b=_fmt(b['quantity'])))
        score = int(round(points / possible * 100)) if possible else 0
        if possible <= 30:
            score = min(score, 70)  # the amount alone never makes a sure pair
        if identity < 0 and not same_ref:
            score = min(score, 30)  # another partner or product, and nothing else ties them
        if identity >= 0:
            if same_ref:
                score = max(score, 85)
            elif same_text and identity >= 1:
                score = max(score, 80)
            elif same_text:
                score = max(score, 70)
            elif identity >= 3:
                score = max(score, 80)
        return score, agree, differ

    # ----- pairing -----
    def align(self, items_a, items_b):
        """[(A items, B items, score, agree, differ, state)]"""
        pairs = []
        free_a = list(items_a)
        free_b = list(items_b)
        # 1. What people decided before.
        by_sig_a = {i['signature']: i for i in free_a}
        by_sig_b = {i['signature']: i for i in free_b}
        for a_sig, b_sig in self.approved:
            group_a = [by_sig_a.get(s) for s in a_sig.split('|')]
            group_b = [by_sig_b.get(s) for s in b_sig.split('|')]
            if all(group_a) and all(group_b) and all(i in free_a for i in group_a) and all(i in free_b for i in group_b):
                score, agree, differ = self._group_score(group_a, group_b)
                pairs.append((group_a, group_b, score, agree, differ, 'approved'))
                for i in group_a:
                    free_a.remove(i)
                for i in group_b:
                    free_b.remove(i)
        # 2. Records that share a reference and are split differently: an invoice in one
        #    list, its lines in the other.
        refs_a, refs_b = defaultdict(list), defaultdict(list)
        for i in free_a:
            if _norm_ref(i['reference']):
                refs_a[_norm_ref(i['reference'])].append(i)
        for i in free_b:
            if _norm_ref(i['reference']):
                refs_b[_norm_ref(i['reference'])].append(i)
        for ref in sorted(set(refs_a) & set(refs_b)):
            group_a, group_b = refs_a[ref], refs_b[ref]
            if len(group_a) == 1 and len(group_b) == 1 or len(group_a) + len(group_b) > 40:
                continue
            if any((a['signature'], b['signature']) in self.rejected for a in group_a for b in group_b):
                continue
            score, agree, differ = self._group_score(group_a, group_b)
            agree.insert(0, self.env._('same reference'))
            score = max(score, 85 if differ else 95)
            state = 'auto' if score >= AUTO_SCORE and not differ else 'proposed'
            pairs.append((group_a, group_b, score, agree, differ, state))
            for i in group_a:
                free_a.remove(i)
            for i in group_b:
                free_b.remove(i)
        # 3. One to one, best pairs first.
        candidates = []
        for a, b in self._pairs_to_score(free_a, free_b):
            if (a['signature'], b['signature']) in self.rejected:
                continue
            score, agree, differ = self.score(a, b)
            if score >= PROPOSE_SCORE:
                candidates.append((score, -abs(b['amount'] - a['amount']), id(a), id(b), a, b, agree, differ))
        candidates.sort(key=lambda c: (c[0], c[1]), reverse=True)
        taken_a, taken_b = set(), set()
        best_of = defaultdict(list)
        for c in candidates:
            best_of[id(c[4])].append(c[0])
        for score, _gap, ia, ib, a, b, agree, differ in candidates:
            if ia in taken_a or ib in taken_b:
                continue
            taken_a.add(ia)
            taken_b.add(ib)
            # Two equally good partners: never decide alone.
            tied = sorted(best_of[ia], reverse=True)[1:2] == [score]
            state = 'auto' if score >= AUTO_SCORE and not differ and not tied else 'proposed'
            pairs.append(([a], [b], score, agree, differ, state))
        free_a = [a for a in free_a if id(a) not in taken_a]
        free_b = [b for b in free_b if id(b) not in taken_b]
        # 4. Several records for one: a payment of three invoices.
        for singles, pool, many_side in ((free_b, free_a, 'a'), (free_a, free_b, 'b')):
            for one in list(singles):
                if one not in singles:
                    continue
                found = self._combination(one, [p for p in pool if p in (free_a if many_side == 'a' else free_b)])
                if not found:
                    continue
                group_a, group_b = (list(found), [one]) if many_side == 'a' else ([one], list(found))
                score, agree, differ = self._group_score(group_a, group_b)
                if score < 50:
                    continue  # adding up by chance: nothing else ties them
                pairs.append((group_a, group_b, score, agree, differ, 'proposed'))
                for i in group_a:
                    if i in free_a:
                        free_a.remove(i)
                for i in group_b:
                    if i in free_b:
                        free_b.remove(i)
        # 5. One record left against many: the many minus a few add up to it, and those
        #    few are the difference (a balance from a file against the invoices behind it).
        for single, many, single_side in ((free_a, free_b, 'a'), (free_b, free_a, 'b')):
            if len(single) != 1 or len(many) < 2 or self.comparison.mode == 'match':
                continue
            one = single[0]
            excess = sum(m['amount'] for m in many) - one['amount']
            extra = () if abs(excess) <= self.tolerance else self._subset(many, excess)
            if extra is None:
                # Nothing explains the gap: when the single record is a total (a balance
                # in a file, a budget line), the many are what make it up.
                if one['res_model'] or one['reference']:
                    continue
                extra = ()
            group = [m for m in many if m not in extra]
            if not group:
                continue
            group_a, group_b = ([one], group) if single_side == 'a' else (group, [one])
            score, agree, differ = self._group_score(group_a, group_b)
            pairs.append((group_a, group_b, max(score, 60), agree, differ, 'proposed'))
            single.remove(one)
            for m in group:
                many.remove(m)
        for a in free_a:
            pairs.append(([a], [], 0, [], self._closest(a, items_b, 'B'), 'unpaired'))
        for b in free_b:
            pairs.append(([], [b], 0, [], self._closest(b, items_a, 'A'), 'unpaired'))
        return pairs

    def _closest(self, item, others, side):
        """A hint for a record with no partner: the nearest record on the other side."""
        best = None
        for other in others[:400]:
            score = self.score(item, other)[0] if side == 'B' else self.score(other, item)[0]
            if score >= 25 and (best is None or score > best[0]):
                best = (score, other)
        if not best:
            return []
        other = best[1]
        return [self.env._('closest on side %(s)s: %(r)s %(a)s (%(p)s%% alike)', s=side,
                           r=other['reference'] or other['description'] or '', a=_fmt(other['amount']), p=best[0])]

    def _pairs_to_score(self, free_a, free_b):
        if len(free_a) * len(free_b) <= MAX_PAIRS:
            return itertools.product(free_a, free_b)
        # Large groups: only pairs with a close amount or the same reference.
        by_amount = defaultdict(list)
        by_ref = defaultdict(list)
        for b in free_b:
            by_amount[round(b['amount'])].append(b)
            if b['reference']:
                by_ref[_norm_ref(b['reference'])].append(b)
        out = []
        for a in free_a:
            seen = set()
            for b in by_amount.get(round(a['amount']), []) + by_amount.get(round(a['amount']) + 1, []) + \
                    by_amount.get(round(a['amount']) - 1, []) + by_ref.get(_norm_ref(a['reference']), []):
                if id(b) not in seen:
                    seen.add(id(b))
                    out.append((a, b))
        return out

    def _combination(self, one, pool):
        pool = [p for p in pool if p['amount'] and (p['amount'] > 0) == (one['amount'] > 0)
                and abs(p['amount']) < abs(one['amount']) + self.tolerance]
        if one['partner']:
            same = [p for p in pool if p['partner'] == one['partner']]
            pool = same or pool
        pool = sorted(pool, key=lambda p: abs((p['date'] - one['date']).days) if p['date'] and one['date'] else 0)[:18]
        for n in range(2, 5):
            for combo in itertools.combinations(pool, n):
                if abs(sum(c['amount'] for c in combo) - one['amount']) <= self.tolerance:
                    return combo
        return None

    def _subset(self, items, target):
        """A few items (up to 4) whose amounts add up to target, or None."""
        pool = sorted(items, key=lambda i: -abs(i['amount']))[:22]
        for n in range(1, 5):
            for combo in itertools.combinations(pool, n):
                if abs(sum(c['amount'] for c in combo) - target) <= self.tolerance:
                    return combo
        return None

    def _group_score(self, group_a, group_b):
        merged_a = _merge(group_a)
        merged_b = _merge(group_b)
        score, agree, differ = self.score(merged_a, merged_b)
        if len(group_a) > 1 or len(group_b) > 1:
            count = len(group_a) + len(group_b)
            if abs(merged_a['amount'] - merged_b['amount']) <= self.tolerance:
                agree.insert(0, self.env._('%(n)s records that add up to the same amount', n=count))
            else:
                agree.insert(0, self.env._('%(n)s records taken together', n=count))
            differ = [d for d in differ if not d.startswith(self.env._('reference'))]
        return score, agree, differ


def _merge(items):
    first = items[0]
    return {
        'amount': sum(i['amount'] for i in items), 'quantity': sum(i['quantity'] for i in items),
        'reference': first['reference'] if len(items) == 1 else '', 'description': first['description'],
        'date': max((i['date'] for i in items if i['date']), default=None),
        'partner': first['partner'] if all(i['partner'] == first['partner'] for i in items) else '',
        'product': first['product'] if all(i['product'] == first['product'] for i in items) else '',
        'signature': '|'.join(sorted(i['signature'] for i in items)),
    }


def _typing_hint(env, a, b):
    """The classic signs of a typing slip between two amounts."""
    a, b = round(abs(a), 2), round(abs(b), 2)
    if not a or not b or a == b:
        return ''
    big, small = max(a, b), min(a, b)
    for factor in (10, 100, 1000):
        if abs(big - small * factor) < 0.005:
            return env._(': looks like a misplaced decimal point')
    digits_a, digits_b = ('%.2f' % a).replace('.', ''), ('%.2f' % b).replace('.', '')
    if len(digits_a) == len(digits_b) and sorted(digits_a) == sorted(digits_b):
        diffs = [i for i in range(len(digits_a)) if digits_a[i] != digits_b[i]]
        if len(diffs) == 2 and diffs[1] == diffs[0] + 1:
            return env._(': looks like two digits swapped')
    return ''


def _fmt(value):
    return '{:,.2f}'.format(value)


def _confidence(score):
    return 'high' if score >= 80 else 'medium' if score >= 60 else 'low'


# ---------------------------------------------------------------------------
# Hooks into the result and its lines
# ---------------------------------------------------------------------------
class ReconRunAlign(models.Model):
    _inherit = 'recon.run'

    alignment_ids = fields.One2many('recon.alignment', 'run_id', string='Records')
    alignment_review_count = fields.Integer(compute='_compute_alignment_counts', string='Records to Review')
    alignment_unpaired_count = fields.Integer(compute='_compute_alignment_counts', string='Records Without a Match',
        help='Records on one side for which nothing on the other side fits.')
    alignment_count = fields.Integer(compute='_compute_alignment_counts', string='Aligned Records')
    align_error = fields.Char(readonly=True, string='Record Alignment',
                              help='Why the records could not be aligned on this check.')

    @api.depends('alignment_ids.state')
    def _compute_alignment_counts(self):
        for run in self:
            als = run.alignment_ids
            run.alignment_review_count = len(als.filtered(lambda a: a.state == 'proposed'))
            run.alignment_unpaired_count = len(als.filtered(lambda a: a.state == 'unpaired'))
            run.alignment_count = len(als.filtered(lambda a: a.state != 'rejected'))

    def _suggest(self):
        # The records first: the suggestions point at them.
        self._align_records()
        res = super()._suggest()
        self._suggest_from_records()
        return res

    def _suggest_from_records(self):
        """A suggestion per line whose records show where the difference is."""
        Suggestion = self.env['recon.suggestion']
        for run in self:
            for line in run.alignment_ids.mapped('line_id'):
                als = line.alignment_ids.filtered(lambda a: a.state != 'rejected')
                parts = als.filtered(lambda a: a.side != 'both' or abs(a.difference) > 1e-6)
                if not parts:
                    continue
                explained = sum(a.difference if a.side == 'both' else (a.b_amount if a.side == 'b' else -a.a_amount)
                                for a in parts)
                primary = run.comparison_id.primary_measure_id or run.comparison_id.measure_ids[:1]
                full = abs(explained - line.difference) <= max(primary.tolerance_abs or 0.0, 0.01)
                top = parts.sorted(lambda a: -abs(a.difference if a.side == 'both' else a.a_amount + a.b_amount))[:3]
                names = '; '.join('%s: %s' % (a.name, a.what_differs) for a in top)
                Suggestion.create({
                    'run_id': run.id, 'line_id': line.id, 'kind': 'records',
                    'title': self.env._('%(n)s records make this difference', n=len(parts)) if len(parts) > 1
                    else self.env._('One record makes this difference'),
                    'detail': self.env._('%(names)s. Open them to approve the pairs or find a match.', names=names),
                    'amount': explained, 'confidence': 'high' if full else 'medium', 'action': 'open',
                    'res_model': 'recon.alignment', 'res_ids': parts.ids,
                })

    def _align_records(self):
        """Pair the records behind every line that does not agree."""
        for run in self:
            run.alignment_ids.unlink()
            run.align_error = False
            if run.comparison_id.align_mode == 'off':
                continue
            lines = run.line_ids.filtered(lambda l: l.status != 'matched')
            if run.comparison_id.mode != 'match':
                lines = lines.sorted(lambda l: -abs(l.difference))[:run.comparison_id.align_max_groups or 50]
            if not lines:
                continue
            try:
                with self.env.cr.savepoint():
                    run._store_alignments(lines)
            except UserError as exc:
                run.align_error = str(exc.args[0] if exc.args else exc)
            except Exception as exc:  # noqa: BLE001 - alignment must never break a check
                _logger.info('Record alignment of %s failed', run.name, exc_info=True)
                run.align_error = self.env._('The records could not be aligned: %s', exc)

    def _store_alignments(self, lines):
        aligner = _Aligner(self)
        groups = aligner.items_by_group(lines)
        Alignment = self.env['recon.alignment']
        Item = self.env['recon.alignment.item']
        other = self.comparison_id._column_sources().filtered(lambda s: s.source_type != 'constant')[1:2]
        for line, (items_a, items_b) in groups.items():
            for group_a, group_b, score, agree, differ, state in aligner.align(items_a, items_b):
                owner = (group_a or group_b)[0].get('line') or line
                side = 'both' if group_a and group_b else ('a' if group_a else 'b')
                if side == 'a':
                    differ = [self.env._('only in A: nothing on side B fits')] + differ
                elif side == 'b':
                    differ = [self.env._('only in B: nothing on side A fits')] + differ
                kind = ('many_many' if len(group_a) > 1 and len(group_b) > 1 else 'many_one' if len(group_a) > 1
                        else 'one_many' if len(group_b) > 1 else 'one_one')
                al = Alignment.create({
                    'run_id': self.id, 'line_id': owner.id, 'other_source_id': other.id, 'state': state, 'side': side,
                    'kind': kind, 'score': score, 'confidence': _confidence(score) if side == 'both' else False,
                    'reasons': ', '.join(agree)[:500] or False,
                    'what_differs': (', '.join(differ) if differ else self.env._('nothing'))[:500],
                    'remembered': state == 'approved',
                })
                Item.create([{
                    'alignment_id': al.id, 'side': side_name,
                    **{k: v for k, v in it.items() if k in ('source_id', 'res_model', 'res_id', 'file_row', 'reference',
                                                           'description', 'date', 'partner', 'product', 'amount',
                                                           'quantity', 'signature', 'group_label')},
                } for side_name, group in (('a', group_a), ('b', group_b)) for it in group])
                al._totals()
        self.line_ids._refresh_record_summary()

    def action_align_records(self):
        self.ensure_one()
        self._align_records()
        return self.action_open_alignments()

    def action_open_alignments(self):
        self.ensure_one()
        action = self.env['ir.actions.act_window']._for_xml_id('prisma_reconcile.action_recon_alignment')
        action['domain'] = [('run_id', '=', self.id)]
        action['context'] = {'search_default_to_review': 1}
        action['name'] = self.env._('Records of %s', self.name)
        return action

    def action_approve_likely_pairs(self):
        self.ensure_one()
        todo = self.alignment_ids.filtered(lambda a: a.state == 'proposed' and a.confidence == 'high')
        todo.action_approve()
        return self._reload_action(self.env._('%s pairs approved.', len(todo)))


class ReconRunLineAlign(models.Model):
    _inherit = 'recon.run.line'

    alignment_ids = fields.One2many('recon.alignment', 'line_id', string='Aligned Records')
    record_summary = fields.Char(string='What the Records Show', readonly=True,
                                 help='What the records of this line show: pairs that differ, records with no match '
                                      'and pairs waiting for your review.')

    def _refresh_record_summary(self):
        for line in self:
            als = line.alignment_ids.filtered(lambda a: a.state != 'rejected')
            if not als:
                line.record_summary = False
                continue
            parts = []
            differ = als.filtered(lambda a: a.side == 'both' and abs(a.difference) > 1e-6)
            only_a = als.filtered(lambda a: a.side == 'a')
            only_b = als.filtered(lambda a: a.side == 'b')
            review = als.filtered(lambda a: a.state == 'proposed')
            if differ:
                parts.append(self.env._('%(n)s pairs differ (%(d)s)', n=len(differ), d=_signed(sum(differ.mapped('difference')))))
            if only_a:
                parts.append(self.env._('%(n)s only in A (%(d)s)', n=len(only_a), d=_signed(-sum(only_a.mapped('a_amount')))))
            if only_b:
                parts.append(self.env._('%(n)s only in B (%(d)s)', n=len(only_b), d=_signed(sum(only_b.mapped('b_amount')))))
            if review:
                parts.append(self.env._('%s to review', len(review)))
            line.record_summary = '; '.join(parts) or self.env._('all records align')

    def action_open_alignments(self):
        self.ensure_one()
        action = self.env['ir.actions.act_window']._for_xml_id('prisma_reconcile.action_recon_alignment')
        action['domain'] = [('line_id', '=', self.id)]
        action['context'] = {}
        action['name'] = self.env._('Records of %s', self.name)
        return action


def _signed(value):
    return ('+' if value > 0 else '') + _fmt(value)


class ReconSuggestionAlign(models.Model):
    _inherit = 'recon.suggestion'

    kind = fields.Selection(selection_add=[('records', 'Records That Differ')], ondelete={'records': 'cascade'})


class ReconComparisonAlign(models.Model):
    _inherit = 'recon.comparison'

    align_mode = fields.Selection([('auto', 'After Every Check'), ('off', 'Off')], default='auto', required=True,
                                  string='Align Records',
                                  help='After every check, pair the records behind each line that does not agree, '
                                       'so you see which records make the difference.')
    align_limit = fields.Integer(string='Records to Align', default=5000,
                                 help='The most records of one side that are read to align them.')
    align_max_groups = fields.Integer(string='Lines to Align', default=50,
                                      help='The lines with the largest differences whose records are aligned.')
    alignment_memory_ids = fields.One2many('recon.alignment.memory', 'comparison_id', string='Remembered Decisions')
    alignment_memory_count = fields.Integer(compute='_compute_alignment_memory_count', string='Remembered Pairs',
        help='Pairs people approved or rejected; they are applied again at each check.')

    def _compute_alignment_memory_count(self):
        for rec in self:
            rec.alignment_memory_count = len(rec.alignment_memory_ids)


# ---------------------------------------------------------------------------
# Find a Match
# ---------------------------------------------------------------------------
class ReconAlignChoose(models.TransientModel):
    _name = 'recon.align.choose'
    _description = 'Find a Match'

    alignment_id = fields.Many2one('recon.alignment', required=True, ondelete='cascade')
    record_label = fields.Char(related='alignment_id.name', string='Record')
    looking_on = fields.Selection([('a', 'Side A'), ('b', 'Side B')], compute='_compute_looking_on')
    everywhere = fields.Boolean(string='Search All Lines',
                                help='Also look at records of the other side that are under another line, '
                                     'for example booked to another account or partner.')
    candidate_ids = fields.One2many('recon.align.candidate', 'wizard_id', string='Candidates')

    @api.depends('alignment_id.side', 'alignment_id.item_ids')
    def _compute_looking_on(self):
        for wiz in self:
            sides = set(wiz.alignment_id.item_ids.mapped('side'))
            wiz.looking_on = 'a' if sides == {'b'} else 'b'

    def _own_items(self):
        al = self.alignment_id
        mine = 'b' if self.looking_on == 'a' else 'a'
        return al.item_ids.filtered(lambda i: i.side == mine)

    def _fill_candidates(self):
        self.ensure_one()
        self.candidate_ids.unlink()
        al = self.alignment_id
        aligner = _Aligner(al.run_id)
        own = [self._as_item(i) for i in self._own_items()]
        if not own:
            return
        merged = _merge(own)
        side = self.looking_on
        pool = self._pool(aligner, side)
        rows = []
        for item in pool:
            a, b = (item, merged) if side == 'a' else (merged, item)
            score, agree, differ = aligner.score(a, b)
            rows.append((score, item, agree, differ))
        rows.sort(key=lambda r: -r[0])
        self.env['recon.align.candidate'].create([{
            'wizard_id': self.id, 'score': score, 'confidence': _confidence(score),
            'reasons': ', '.join(agree)[:500], 'what_differs': ', '.join(differ)[:500] or self.env._('nothing'),
            **{k: v for k, v in item.items() if k in ('source_id', 'res_model', 'res_id', 'file_row', 'reference',
                                                     'description', 'date', 'partner', 'product', 'amount', 'quantity',
                                                     'signature', 'group_label')},
            'from_alignment_id': item.get('alignment_id'),
        } for score, item, agree, differ in rows[:60]])

    @staticmethod
    def _as_item(rec):
        return {
            'source_id': rec.source_id.id, 'res_model': rec.res_model or False, 'res_id': rec.res_id or 0,
            'file_row': rec.file_row or 0, 'reference': rec.reference or '', 'description': rec.description or '',
            'date': rec.date or None, 'partner': rec.partner or '', 'product': rec.product or '',
            'amount': rec.amount or 0.0, 'quantity': rec.quantity or 0.0, 'signature': rec.signature or '',
            'group_label': rec.group_label or '',
        }

    def _pool(self, aligner, side):
        """Records of the other side that no person has decided on yet."""
        al = self.alignment_id
        run = al.run_id
        domain = [('alignment_id.run_id', '=', run.id), ('side', '=', side), ('alignment_id', '!=', al.id),
                  ('alignment_id.state', 'in', ('unpaired', 'proposed', 'auto'))]
        if not self.everywhere and al.line_id and run.comparison_id.mode != 'match':
            domain.append(('alignment_id.line_id', '=', al.line_id.id))
        pool = []
        for rec in self.env['recon.alignment.item'].search(domain):
            item = self._as_item(rec)
            item['alignment_id'] = rec.alignment_id.id
            pool.append(item)
        if self.everywhere and run.comparison_id.mode != 'match':
            # Records under lines that agree are not stored: read them from the source.
            seen = {i['signature'] for i in pool} | set(run.alignment_ids.item_ids.mapped('signature'))
            pool += [i for i in self._records_elsewhere(aligner, side) if i['signature'] not in seen][:500]
        return pool

    def _records_elsewhere(self, aligner, side):
        comparison = aligner.comparison
        run = self.alignment_id.run_id
        sources = comparison._column_sources().filtered(lambda s: s.source_type != 'constant')
        wanted = sources[0] if side == 'a' else sources[1:2]
        ctx = comparison._run_context((run.date_from, run.date_to), run.company_ids.ids)
        record_ctx = dict(ctx, mode='match')
        rates = comparison._currency_rates(ctx)
        out = []
        line = self.alignment_id.line_id
        for src in comparison.source_ids.filtered(lambda s: s.source_type != 'constant'):
            target = src.merge_into_id if src.merge_into_id in sources else src
            if target != wanted:
                continue
            rows = src._fetch(record_ctx)[:aligner.comparison.align_limit or 5000]
            for row in rows:
                values = comparison._convert_row(src, row, ctx, rates)
                item = aligner._item(src, row, values, line)
                item['group_label'] = ' / '.join(l for l in (row.get('labels') or []) if l)
                item.pop('line', None)
                out.append(item)
        return out

    def action_search_everywhere(self):
        self.everywhere = True
        self._fill_candidates()
        return {'type': 'ir.actions.act_window', 'res_model': self._name, 'res_id': self.id, 'view_mode': 'form',
                'target': 'new', 'name': self.env._('Find a Match')}

    def _align_with(self, candidates):
        """Put the chosen records with this one, approved."""
        self.ensure_one()
        al = self.alignment_id
        side = self.looking_on
        Item = self.env['recon.alignment.item']
        if al.side == 'both':
            # Changing the partner: the old one goes back to the unpaired records.
            old = al.item_ids.filtered(lambda i: i.side == side)
            if old:
                alone = al.copy({'state': 'unpaired', 'side': side, 'score': 0, 'confidence': False,
                                 'reasons': False, 'remembered': False,
                                 'what_differs': self.env._('Only in A') if side == 'a' else self.env._('Only in B')})
                alone.item_ids.unlink()
                old.write({'alignment_id': alone.id})
                alone._totals()
        for cand in candidates:
            source_al = cand.from_alignment_id
            if source_al:
                moved = source_al.item_ids.filtered(lambda i: i.signature == cand.signature and i.side == side)
                moved.write({'alignment_id': al.id})
                if not source_al.item_ids:
                    source_al.unlink()
                elif source_al.exists():
                    source_al._totals()
            else:
                Item.create({'alignment_id': al.id, 'side': side, **{f: cand[f] for f in (
                    'res_model', 'res_id', 'file_row', 'reference', 'description', 'date', 'partner', 'product',
                    'amount', 'quantity', 'signature', 'group_label')}, 'source_id': cand.source_id.id})
        aligner = _Aligner(al.run_id)
        items_a = [self._as_item(i) for i in al.item_ids.filtered(lambda i: i.side == 'a')]
        items_b = [self._as_item(i) for i in al.item_ids.filtered(lambda i: i.side == 'b')]
        score, agree, differ = aligner._group_score(items_a, items_b) if items_a and items_b else (0, [], [])
        group_lines = {i['group_label'] for i in items_a + items_b if i['group_label']}
        if len(group_lines) > 1:
            differ.append(self.env._('under different lines: %s', ' / '.join(sorted(group_lines))))
        al.write({'side': 'both', 'score': score, 'confidence': _confidence(score),
                  'kind': ('many_many' if len(items_a) > 1 and len(items_b) > 1 else 'many_one' if len(items_a) > 1
                           else 'one_many' if len(items_b) > 1 else 'one_one'),
                  'reasons': (self.env._('chosen by %s', self.env.user.name) + (', ' + ', '.join(agree) if agree else ''))[:500],
                  'what_differs': (', '.join(differ) or self.env._('nothing'))[:500]})
        al._totals()
        al._decide('approved')
        return al


class ReconAlignCandidate(models.TransientModel):
    _name = 'recon.align.candidate'
    _description = 'Possible Match'
    _order = 'score desc, id'

    wizard_id = fields.Many2one('recon.align.choose', required=True, ondelete='cascade')
    from_alignment_id = fields.Many2one('recon.alignment', ondelete='set null')
    score = fields.Integer()
    confidence = fields.Selection(CONFIDENCE, string='How Sure')
    reasons = fields.Char(string='What Agrees',
        help='The details both records share.')
    what_differs = fields.Char(string='What Differs')
    source_id = fields.Many2one('recon.source', string='Source')
    res_model = fields.Char()
    res_id = fields.Integer()
    file_row = fields.Integer(string='File Row')
    signature = fields.Char()
    reference = fields.Char()
    description = fields.Char()
    date = fields.Date()
    partner = fields.Char()
    product = fields.Char()
    amount = fields.Float()
    quantity = fields.Float()
    group_label = fields.Char(string='Line')

    def action_pick(self):
        self.ensure_one()
        al = self.wizard_id._align_with(self)
        return {'type': 'ir.actions.act_window', 'res_model': 'recon.alignment', 'res_id': al.id,
                'view_mode': 'form', 'views': [(False, 'form')], 'target': 'current'}

    def action_open(self):
        self.ensure_one()
        if not (self.res_model and self.res_id):
            raise UserError(self.env._('This record comes from a file (row %s) and cannot be opened in Odoo.', self.file_row or '?'))
        return {'type': 'ir.actions.act_window', 'res_model': self.res_model, 'res_id': self.res_id,
                'view_mode': 'form', 'views': [(False, 'form')], 'target': 'new'}
