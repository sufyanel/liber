"""One-screen editor for the usual reconciliation: two sides, one "match by" field and one number.

The fields below are views on the sides, keys and measures of the reconciliation. Writing them creates or
updates those records, so the simple screen and the advanced screen always show the same thing.
"""
import base64

from odoo import api, fields, models

from .recon_source import binary_bytes

KINDS = [
    ('model', 'Odoo Records'),
    ('file', 'Uploaded File'),
    ('report', 'Accounting Report'),
    ('remote', 'Another Odoo Database'),
    ('sql', 'SQL Query'),
    ('constant', 'Fixed Value'),
]
SIDE_FIELDS = ['name', 'kind', 'model_id', 'domain', 'date_field', 'match_field', 'amount_field', 'sign', 'formula',
               'file_data', 'file_name', 'constant', 'report_id', 'report_codes']


def _side_fields(letter):
    label = letter.upper()
    return {
        'side_%s_name' % letter: fields.Char(string='Name (side %s)' % label, compute='_compute_simple', inverse='_inverse_simple',
                                             help='A short name, for example General ledger or Bank file.'),
        'side_%s_kind' % letter: fields.Selection(KINDS, string='Data from (side %s)' % label, compute='_compute_simple',
                                                  inverse='_inverse_simple'),
        'side_%s_model_id' % letter: fields.Many2one('ir.model', string='Data (side %s)' % label, compute='_compute_simple',
                                                     inverse='_inverse_simple', domain="[('transient', '=', False)]",
                                                     help='Which Odoo records, for example Journal Item or Quant.'),
        'side_%s_model_name' % letter: fields.Char(compute='_compute_simple_model_name'),
        'side_%s_domain' % letter: fields.Char(string='Only records where (side %s)' % label, compute='_compute_simple',
                                               inverse='_inverse_simple'),
        'side_%s_date_field' % letter: fields.Char(string='Date (side %s)' % label, compute='_compute_simple', inverse='_inverse_simple',
                                                   help='Date used to keep only the period.'),
        'side_%s_match_field' % letter: fields.Char(string='Match by (side %s)' % label, compute='_compute_simple',
                                                    inverse='_inverse_simple',
                                                    help='Field (or file column) that says which lines belong together, '
                                                         'for example the account or the product reference. '
                                                         'Leave empty to compare totals.'),
        'side_%s_amount_field' % letter: fields.Char(string='Number (side %s)' % label, compute='_compute_simple',
                                                     inverse='_inverse_simple',
                                                     help='Field (or file column) to add up, for example balance or '
                                                          'quantity. Leave empty to count records.'),
        'side_%s_sign' % letter: fields.Selection([('keep', 'As Is'), ('reverse', 'Reversed')],
                                                  string='Sign (side %s)' % label, compute='_compute_simple', inverse='_inverse_simple',
                                                  help='Reverse it when one side shows credits as negative numbers.'),
        'side_%s_file_data' % letter: fields.Binary(string='File (side %s)' % label, compute='_compute_simple', inverse='_inverse_simple'),
        'side_%s_file_name' % letter: fields.Char(compute='_compute_simple', inverse='_inverse_simple'),
        'side_%s_columns' % letter: fields.Text(string='Columns in the file (side %s)' % label, compute='_compute_simple'),
        'side_%s_formula' % letter: fields.Char(string='Formula (side %s)' % label, compute='_compute_simple', inverse='_inverse_simple',
                                                help='Optional. Calculates the number, for example (debit or 0) - (credit or 0) '
                                                     'for a file, or rec.debit - rec.credit for Odoo data.'),
        'side_%s_constant' % letter: fields.Float(string='Expected value (side %s)' % label, compute='_compute_simple',
                                                  inverse='_inverse_simple'),
        'side_%s_report_id' % letter: fields.Many2one('account.report', string='Report (side %s)' % label, compute='_compute_simple',
                                                      inverse='_inverse_simple'),
        'side_%s_report_codes' % letter: fields.Char(string='Report line codes (side %s)' % label, compute='_compute_simple',
                                                     inverse='_inverse_simple', help='For example TA for total assets.'),
        'side_%s_id' % letter: fields.Many2one('recon.source', string='Side %s' % label, compute='_compute_simple'),
    }


class ReconComparisonSimple(models.Model):
    _inherit = 'recon.comparison'

    advanced = fields.Boolean(string='Advanced Options',
                              help='Show every option: more sides, several match fields and numbers, value translation, '
                                   'matching rules, automatic checks, approval, schedule and adjustments.')
    is_simple = fields.Boolean(compute='_compute_simple', string='Fits the Simple Screen')
    match_label = fields.Char(string='Match Lines by', compute='_compute_simple', inverse='_inverse_simple',
                              help='Name shown in results, for example Account, Partner or Product.')
    number_label = fields.Char(string='Number Compared', compute='_compute_simple', inverse='_inverse_simple',
                               help='Name shown in results, for example Balance or Quantity.')
    allowed_difference = fields.Float(string='Allowed Difference', compute='_compute_simple', inverse='_inverse_simple',
                                      help='Differences up to this amount count as matching.')

    locals().update(_side_fields('a'))
    locals().update(_side_fields('b'))

    def _fits_simple(self):
        self.ensure_one()
        columns = self._column_sources()
        return (len(columns) <= 2 and len(self.source_ids) == len(columns) and len(self.key_ids) <= 1
                and len(self.measure_ids) <= 1)

    def _simple_parts(self):
        sources = self._column_sources()
        key = self.key_ids.sorted(lambda k: (k.sequence, k.id))[:1]
        measure = self.primary_measure_id or self.measure_ids[:1]
        return sources[:1], sources[1:2], key, measure

    @api.depends('source_ids', 'source_ids.name', 'source_ids.source_type', 'source_ids.model_id', 'source_ids.domain',
                 'source_ids.date_path', 'source_ids.key_ids.path', 'source_ids.measure_ids.path',
                 'source_ids.measure_ids.factor', 'source_ids.measure_ids.constant', 'source_ids.measure_ids.expression', 'source_ids.merge_into_id',
                 'source_ids.report_id', 'source_ids.report_line_codes', 'key_ids', 'key_ids.name',
                 'measure_ids', 'measure_ids.name', 'measure_ids.tolerance_abs')
    def _compute_simple(self):
        for rec in self:
            a, b, key, measure = rec._simple_parts()
            rec.is_simple = rec._fits_simple()
            rec.match_label = key.name or False
            rec.number_label = measure.name or False
            rec.allowed_difference = measure.tolerance_abs if measure else rec.env.company.recon_allowed_difference
            for letter, src in (('a', a), ('b', b)):
                kline = src.key_ids.filtered(lambda l: l.key_id == key)[:1] if src else src
                mline = src.measure_ids.filtered(lambda l: l.measure_id == measure)[:1] if src else src
                rec['side_%s_id' % letter] = src
                rec['side_%s_name' % letter] = src.name or False
                rec['side_%s_kind' % letter] = src.source_type or 'model'
                rec['side_%s_model_id' % letter] = src.model_id
                rec['side_%s_domain' % letter] = src.domain or '[]'
                rec['side_%s_date_field' % letter] = src.date_path or False
                rec['side_%s_match_field' % letter] = kline.path if kline else False
                rec['side_%s_amount_field' % letter] = mline.path if mline else False
                rec['side_%s_sign' % letter] = 'reverse' if mline and mline.factor < 0 else 'keep'
                rec['side_%s_file_data' % letter] = src.file_data if src else False
                rec['side_%s_file_name' % letter] = src.file_name or False
                rec['side_%s_columns' % letter] = src.file_columns or False
                rec['side_%s_constant' % letter] = mline.constant if mline else 0.0
                rec['side_%s_formula' % letter] = mline.expression if mline else False
                rec['side_%s_report_id' % letter] = src.report_id
                rec['side_%s_report_codes' % letter] = src.report_line_codes or False

    @api.depends('side_a_model_id', 'side_b_model_id')
    def _compute_simple_model_name(self):
        for rec in self:
            rec.side_a_model_name = rec.side_a_model_id.model or False
            rec.side_b_model_name = rec.side_b_model_id.model or False

    @api.onchange('side_a_model_id', 'side_b_model_id')
    def _onchange_simple_model(self):
        for letter in ('a', 'b'):
            model = self['side_%s_model_id' % letter]
            if model and model.model in self.env and not self['side_%s_date_field' % letter]:
                flds = self.env[model.model]._fields
                for name in ('date', 'date_order', 'invoice_date', 'create_date'):
                    if name in flds:
                        self['side_%s_date_field' % letter] = name
                        break
            if model and not self['side_%s_name' % letter]:
                self['side_%s_name' % letter] = model.name

    def _path_label(self, model_rec, path):
        """Readable name of a field path, for example 'Account' for account_id."""
        if not path:
            return False
        if not model_rec or model_rec.model not in self.env:
            return path.replace('_', ' ').strip().title()
        model, label = self.env[model_rec.model], False
        for part in path.split('.'):
            field = model._fields.get(part)
            if not field:
                return path.replace('_', ' ').strip().title()
            label = field.string
            if field.relational:
                model = self.env[field.comodel_name]
        return label

    def _inverse_simple(self):
        for rec in self:
            vals = {f: rec[f] for f in ('match_label', 'number_label', 'allowed_difference')}
            sides = {letter: {f: rec['side_%s_%s' % (letter, f)] for f in SIDE_FIELDS} for letter in ('a', 'b')}
            if not vals['match_label']:
                vals['match_label'] = rec._path_label(sides['a']['model_id'], sides['a']['match_field']) \
                    or rec._path_label(sides['b']['model_id'], sides['b']['match_field'])
            if not vals['number_label']:
                vals['number_label'] = rec._path_label(sides['a']['model_id'], sides['a']['amount_field']) \
                    or rec._path_label(sides['b']['model_id'], sides['b']['amount_field'])
            if rec.source_ids and not rec._fits_simple():
                continue
            a, b, key, measure = rec._simple_parts()
            if not key:
                key = self.env['recon.key'].create({'comparison_id': rec.id, 'name': vals['match_label'] or self.env._('Match')})
            elif vals['match_label'] and key.name != vals['match_label']:
                key.name = vals['match_label']
            if not measure:
                path = sides['a']['amount_field'] or sides['b']['amount_field'] or ''
                last = path.split('.')[-1].lower()
                kind = 'quantity' if any(w in last for w in ('qty', 'quantity', 'unit_amount', 'hours')) else 'amount'
                measure = self.env['recon.measure'].create({'comparison_id': rec.id, 'is_primary': True, 'kind': kind,
                                                            'name': vals['number_label'] or self.env._('Amount')})
                if not vals['allowed_difference']:
                    vals['allowed_difference'] = rec.env.company.recon_allowed_difference
            measure_vals = {'tolerance_abs': vals['allowed_difference'] or 0.0}
            if vals['number_label']:
                measure_vals['name'] = vals['number_label']
            measure.write(measure_vals)
            for letter, src, seq in (('a', a, 10), ('b', b, 20)):
                side = sides[letter]
                if not src and not (side['name'] or side['model_id'] or side['file_data'] or side['kind'] in ('constant', 'report')):
                    continue
                svals = {
                    'name': side['name'] or (side['model_id'].name if side['model_id'] else self.env._('Side %s', letter.upper())),
                    'source_type': side['kind'] or 'model',
                    'model_id': side['model_id'].id if side['model_id'] else False,
                    'domain': side['domain'] or '[]',
                    'date_path': side['date_field'] or False,
                    'report_id': side['report_id'].id if side['report_id'] else False,
                    'report_line_codes': side['report_codes'] or False,
                }
                if side['file_name']:
                    svals['file_name'] = side['file_name']
                if side['file_data']:
                    new = binary_bytes(side['file_data'])
                    if not src or new != binary_bytes(src.file_data):
                        svals['file_data'] = base64.b64encode(new).decode()
                if src:
                    src.write(svals)
                else:
                    src = self.env['recon.source'].create(dict(svals, comparison_id=rec.id, sequence=seq))
                kline = src.key_ids.filtered(lambda l: l.key_id == key)[:1]
                if side['match_field']:
                    if kline:
                        kline.path = side['match_field']
                    else:
                        self.env['recon.source.key'].create({'source_id': src.id, 'key_id': key.id, 'path': side['match_field']})
                elif kline:
                    kline.unlink()
                mline = src.measure_ids.filtered(lambda l: l.measure_id == measure)[:1]
                mvals = {
                    'path': side['amount_field'] or False,
                    'aggregator': 'sum' if side['amount_field'] or side['kind'] == 'constant' else 'count',
                    'factor': -1.0 if side['sign'] == 'reverse' else 1.0,
                    'constant': side['constant'] or 0.0,
                    'expression': side['formula'] or False,
                }
                if mline:
                    mline.write(mvals)
                else:
                    self.env['recon.source.measure'].create(dict(mvals, source_id=src.id, measure_id=measure.id))
            if rec.mode != 'match':
                has_key = any(sides[l]['match_field'] for l in ('a', 'b'))
                rec.mode = 'balance' if has_key else 'total'
        self.invalidate_recordset()

    summary_sentence = fields.Html(compute='_compute_summary_sentence', sanitize=False, string='In Short')

    @api.depends('source_ids.name', 'source_ids.model_id', 'source_ids.source_type', 'key_ids.name', 'measure_ids.name',
                 'period_preset', 'period_mode', 'mode', 'date_grouping')
    def _compute_summary_sentence(self):
        from html import escape
        presets = dict(self._fields['period_preset'].selection)
        for rec in self:
            sides = rec._column_sources() if rec.source_ids else []
            if len(sides) < 2:
                rec.summary_sentence = '<p class="text-muted mb-0">%s</p>' % escape(self.env._(
                    'Fill in Side A and Side B below. The app adds up both sides and shows the lines that do not agree.'))
                continue
            names = ['<b>%s</b>' % escape(s.name or '') for s in sides]
            measure = rec.primary_measure_id or rec.measure_ids[:1]
            per = ', '.join(rec.key_ids.mapped('name'))
            text = self.env._('Compares %(a)s with %(b)s', a=names[0], b=' + '.join(names[1:]))
            if measure:
                text += ' ' + self.env._('(%(m)s)', m=escape(measure.name.lower()))
            if rec.mode == 'match':
                text += ', ' + self.env._('pairing transaction by transaction')
            elif per:
                text += ', ' + self.env._('per <b>%(p)s</b>', p=escape(per.lower()))
            if rec.date_grouping and rec.date_grouping != 'none':
                text += ', ' + self.env._('split by %(g)s', g=dict(rec._fields['date_grouping'].selection)[rec.date_grouping].lower())
            text += ', ' + self.env._('for <b>%(p)s</b>.', p=escape((presets.get(rec.period_preset) or '').lower()))
            rec.summary_sentence = '<p class="mb-0">%s</p>' % text

    open_line_count = fields.Integer(compute='_compute_dashboard', string='To Explain')
    to_approve_count = fields.Integer(compute='_compute_dashboard', string='To Approve')

    def _compute_dashboard(self):
        lines = self.env['recon.run.line']
        for rec in self:
            if not rec._origin.id:
                rec.open_line_count = rec.to_approve_count = 0
                continue
            last = rec._origin.last_run_id
            rec.open_line_count = lines.search_count([('run_id', '=', last.id), ('status', '!=', 'matched'),
                                                      ('resolution', '=', 'open')]) if last else 0
            rec.to_approve_count = self.env['recon.run'].search_count([('comparison_id', '=', rec._origin.id),
                                                                       ('review_state', '=', 'to_review')])

    def action_open_open_lines(self):
        self.ensure_one()
        action = self.env['ir.actions.act_window']._for_xml_id('prisma_reconcile.action_recon_run_line')
        action['domain'] = [('run_id', '=', self.last_run_id.id)]
        action['context'] = {'search_default_open': 1}
        action['name'] = self.env._('To Explain: %s', self.name)
        return action

    def action_open_to_approve(self):
        self.ensure_one()
        action = self.env['ir.actions.act_window']._for_xml_id('prisma_reconcile.action_recon_run')
        action['domain'] = [('comparison_id', '=', self.id)]
        action['context'] = {'search_default_to_review': 1}
        return action

    def action_side_settings(self):
        self.ensure_one()
        side = self.side_b_id if self.env.context.get('side') == 'b' else self.side_a_id
        return {'type': 'ir.actions.act_window', 'res_model': 'recon.source', 'res_id': side.id, 'view_mode': 'form',
                'target': 'new', 'name': side.name}
