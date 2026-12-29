import base64
import json

from odoo import api, fields, models
from odoo.exceptions import UserError
from odoo.tools import html_escape

from ..models.recon_comparison import PERIOD_PRESETS
from ..models.recon_recipes import available_recipes
from ..models.recon_source import binary_bytes


class ReconRunWizard(models.TransientModel):
    _name = 'recon.run.wizard'
    _description = 'Check a Period'

    comparison_ids = fields.Many2many('recon.comparison', string='Comparisons', required=True)
    period_preset = fields.Selection(PERIOD_PRESETS, default='last_month', required=True, string='Period')
    date_from = fields.Date(string='From')
    date_to = fields.Date(string='To')
    company_ids = fields.Many2many('res.company', string='Companies', default=lambda self: self.env.companies,
                                   help='Leave empty to use the companies of each comparison.')
    background = fields.Boolean(string='Check in the Background')

    @api.onchange('period_preset', 'comparison_ids')
    def _onchange_period(self):
        comparison = self.comparison_ids[:1]
        if comparison and self.period_preset != 'custom':
            self.date_from, self.date_to = comparison._period_for(self.period_preset)

    @api.model
    def default_get(self, fields_list):
        res = super().default_get(fields_list)
        ids = self.env.context.get('default_comparison_ids')
        if ids and isinstance(ids, list) and ids and isinstance(ids[0], (list, tuple)):
            comparisons = self.env['recon.comparison'].browse(ids[0][2])
            if len(comparisons) == 1:
                res['period_preset'] = comparisons.period_preset
                res['date_from'], res['date_to'] = comparisons._default_period()
        return res

    def action_run(self):
        self.ensure_one()
        runs = self.env['recon.run']
        for comparison in self.comparison_ids:
            if self.period_preset == 'custom':
                date_from, date_to = self.date_from, self.date_to
            else:
                date_from, date_to = comparison._period_for(self.period_preset)
            companies = self.company_ids.ids or comparison.company_ids.ids or None
            runs |= comparison._start_runs(date_from, date_to, companies, background=self.background or None)
        if len(runs) == 1:
            return runs.action_open()
        return {'type': 'ir.actions.act_window', 'res_model': 'recon.run', 'view_mode': 'list,form',
                'domain': [('id', 'in', runs.ids)], 'name': self.env._('Results')}


class ReconRecipeWizard(models.TransientModel):
    _name = 'recon.recipe.wizard'
    _description = 'Add Reconciliations from Templates'

    line_ids = fields.One2many('recon.recipe.wizard.line', 'wizard_id', string='Recipes')
    company_id = fields.Many2one('res.company', default=lambda self: self.env.company, required=True,
                                 help='Accounts and settings are read from this company.')

    @api.model
    def default_get(self, fields_list):
        res = super().default_get(fields_list)
        existing = set(self.env['recon.comparison'].with_context(active_test=False).search([]).mapped('recipe_code'))
        lines = []
        for code, name, _func, summary in available_recipes(self.env):
            lines.append((0, 0, {'code': code, 'name': name, 'summary': summary, 'exists': code in existing}))
        res['line_ids'] = lines
        return res

    def action_create(self):
        self.ensure_one()
        chosen = self.line_ids.filtered('selected')
        if not chosen:
            raise UserError(self.env._('Select at least one template.'))
        funcs = {code: func for code, _n, func, _s in available_recipes(self.env)}
        created = self.env['recon.comparison']
        for line in chosen:
            data = funcs[line.code](self.env, self.company_id)
            data['recipe_code'] = line.code
            created |= self.env['recon.comparison']._import_dict(data, {'company_ids': [(6, 0, self.company_id.ids)]})
        return {'type': 'ir.actions.act_window', 'res_model': 'recon.comparison',
                'view_mode': 'kanban,list,form' if len(created) > 1 else 'form',
                'res_id': created.id if len(created) == 1 else False,
                'domain': [('id', 'in', created.ids)], 'name': self.env._('New Reconciliations')}


class ReconRecipeWizardLine(models.TransientModel):
    _name = 'recon.recipe.wizard.line'
    _description = 'Template'

    wizard_id = fields.Many2one('recon.recipe.wizard', ondelete='cascade')
    selected = fields.Boolean(string='Create')
    code = fields.Char()
    name = fields.Char(readonly=True)
    summary = fields.Char(readonly=True)
    exists = fields.Boolean(string='Already Created', readonly=True)


class ReconAdjustWizard(models.TransientModel):
    _name = 'recon.adjust.wizard'
    _description = 'Create Adjusting Entry'

    line_ids = fields.Many2many('recon.run.line', string='Lines')
    journal_id = fields.Many2one('account.journal', required=True, domain="[('type', '=', 'general')]")
    date = fields.Date(required=True)
    account_id = fields.Many2one('account.account', string='Account to Adjust', required=True)
    counter_account_id = fields.Many2one('account.account', string='Counterpart Account', required=True)
    sign = fields.Selection([('plus', 'Difference (B - A)'), ('minus', 'Opposite (A - B)')],
                            default='plus', required=True, string='Amount Booked')
    use_partner = fields.Boolean(string='Put the Partner of the Key on the Lines', default=True)
    ref = fields.Char(string='Reference')
    total = fields.Float(compute='_compute_total')

    @api.model
    def default_get(self, fields_list):
        res = super().default_get(fields_list)
        lines = self.env['recon.run.line'].browse(self.env.context.get('active_ids') or [])
        lines = lines.filtered(lambda l: l.status != 'matched' and abs(l.difference) > 0.0001 and not l.adjustment_move_id)
        if not lines:
            raise UserError(self.env._('Select lines with a difference and no adjusting entry yet.'))
        comparison = lines.run_id.comparison_id[:1]
        res.update({
            'line_ids': [(6, 0, lines.ids)], 'date': lines.run_id[:1].date_to or fields.Date.context_today(self),
            'journal_id': comparison.adj_journal_id.id, 'account_id': comparison.adj_account_id.id,
            'counter_account_id': comparison.adj_counter_account_id.id, 'sign': comparison.adj_sign or 'plus',
            'ref': self.env._('Reconciliation %s', lines.run_id[:1].name),
        })
        return res

    @api.depends('line_ids', 'sign')
    def _compute_total(self):
        for wiz in self:
            factor = 1 if wiz.sign == 'plus' else -1
            wiz.total = sum(l.difference for l in wiz.line_ids) * factor

    def action_create(self):
        self.ensure_one()
        factor = 1 if self.sign == 'plus' else -1
        move_lines = []
        for line in self.line_ids:
            amount = line.difference * factor
            partner = False
            if self.use_partner:
                for text in (line.key_text or '').split('\x1f'):
                    if text.startswith('res.partner,') and text.split(',')[1].isdigit():
                        partner = int(text.split(',')[1])
            label = '%s - %s' % (self.ref or '', line.name)
            move_lines.append((0, 0, {'account_id': self.account_id.id, 'name': label, 'partner_id': partner,
                                      'debit': amount if amount > 0 else 0.0, 'credit': -amount if amount < 0 else 0.0}))
            move_lines.append((0, 0, {'account_id': self.counter_account_id.id, 'name': label, 'partner_id': partner,
                                      'debit': -amount if amount < 0 else 0.0, 'credit': amount if amount > 0 else 0.0}))
        move = self.env['account.move'].create({
            'move_type': 'entry', 'journal_id': self.journal_id.id, 'date': self.date, 'ref': self.ref,
            'line_ids': move_lines,
        })
        self.line_ids.with_context(recon_system=True).write({'adjustment_move_id': move.id, 'resolution': 'to_fix'})
        for run in self.line_ids.run_id:
            run.message_post(body=self.env._('Draft adjusting entry %s created for %s lines.', move.display_name,
                                             len(self.line_ids.filtered(lambda l: l.run_id == run))))
        return {'type': 'ir.actions.act_window', 'res_model': 'account.move', 'res_id': move.id, 'view_mode': 'form'}


class ReconImportWizard(models.TransientModel):
    _name = 'recon.import.wizard'
    _description = 'Import a Comparison'

    file_data = fields.Binary(string='File', required=True)
    file_name = fields.Char()

    def action_import(self):
        self.ensure_one()
        try:
            data = json.loads(binary_bytes(self.file_data))
        except (ValueError, TypeError) as exc:
            raise UserError(self.env._('This file is not an exported reconciliation: %s', exc))
        comparison = self.env['recon.comparison']._import_dict(data)
        return {'type': 'ir.actions.act_window', 'res_model': 'recon.comparison', 'res_id': comparison.id,
                'view_mode': 'form'}


class ReconLineWizard(models.TransientModel):
    _name = 'recon.line.wizard'
    _description = 'Explain Lines'

    line_ids = fields.Many2many('recon.run.line')
    reason_id = fields.Many2one('recon.reason')
    resolution = fields.Selection([('open', 'To Explain'), ('explained', 'Explained'), ('to_fix', 'To Correct'),
                                   ('fixed', 'Corrected'), ('accepted', 'Accepted')])
    assigned_user_id = fields.Many2one('res.users', string='Assigned To')
    note = fields.Text(help='Added to the note of every line.')

    @api.model
    def default_get(self, fields_list):
        res = super().default_get(fields_list)
        res['line_ids'] = [(6, 0, self.env.context.get('active_ids') or [])]
        return res

    @api.onchange('reason_id')
    def _onchange_reason(self):
        if self.reason_id and not self.resolution:
            self.resolution = self.reason_id.resolution

    def action_apply(self):
        self.ensure_one()
        for line in self.line_ids:
            vals = {}
            if self.reason_id:
                vals['reason_id'] = self.reason_id.id
            if self.resolution:
                vals['resolution'] = self.resolution
            if self.assigned_user_id:
                vals['assigned_user_id'] = self.assigned_user_id.id
            if self.note:
                vals['note'] = ((line.note + '\n') if line.note else '') + self.note
            if vals:
                line.write(vals)
        return {'type': 'ir.actions.act_window_close'}


class ReconFileWizard(models.TransientModel):
    _name = 'recon.file.wizard'
    _description = 'Rows of a File'

    name = fields.Char(readonly=True)
    content = fields.Html(readonly=True, sanitize=False)

    @api.model
    def open_rows(self, source, numbers, title):
        numbers = sorted(set(numbers))[:500]
        html = ''
        if source.source_type == 'file' and source.file_data:
            header, rows = source._read_file()
            wanted = set(numbers)
            body = ''.join(
                '<tr><td>%s</td>%s</tr>' % (n, ''.join('<td>%s</td>' % html_escape('' if data.get(h) is None else data.get(h))
                                                      for h in header))
                for n, data in rows if n in wanted)
            html = ('<table class="table table-sm table-striped"><thead><tr><th>%s</th>%s</tr></thead><tbody>%s</tbody></table>'
                    % (self.env._('Row'), ''.join('<th>%s</th>' % html_escape(h) for h in header), body))
        else:
            html = '<p>%s</p>' % html_escape(self.env._('Rows: %s', ', '.join(map(str, numbers)) or '-'))
        wizard = self.create({'name': '%s - %s' % (source.name, title), 'content': html})
        return {'type': 'ir.actions.act_window', 'res_model': self._name, 'res_id': wizard.id, 'view_mode': 'form',
                'target': 'new', 'name': wizard.name}
