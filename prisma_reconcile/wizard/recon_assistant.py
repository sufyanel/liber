"""New Reconciliation assistant: one plain question per step.

Step 1 asks what to check: a ready made template or "build my own". Building your own asks for the first list,
the second list, what to compare them per and the period, all in accounting words. Everything ends up as a normal
reconciliation, so the full form stays available for later changes.
"""
import base64
from ast import literal_eval

from odoo import api, fields, models
from odoo.exceptions import UserError
from odoo.fields import Domain

from ..models.recon_comparison import PERIOD_PRESETS
from ..models.recon_presets import PER, available_choices
from ..models.recon_recipes import RECIPES, available_recipes
from ..models.recon_source import binary_bytes, column_identifier

TEMPLATE_AREAS = {
    'balance_sheet_balances': 'Accounting', 'report_receivables_vs_invoices': 'Customers',
    'stock_vs_ledger': 'Inventory', 'ar_subledger': 'Customers', 'ap_subledger': 'Vendors',
    'sales_vs_revenue': 'Sales', 'invoices_vs_revenue': 'Sales', 'delivered_vs_invoiced': 'Sales',
    'received_vs_billed': 'Purchases', 'bank_vs_statements': 'Bank and Cash', 'bank_file_matching': 'Bank and Cash',
    'provider_vs_payments': 'Bank and Cash', 'provider_file_matching': 'Bank and Cash',
    'pos_orders_vs_payments': 'Point of Sale', 'sale_tax_consistency': 'Sales', 'payroll_vs_ledger': 'Payroll and Expenses',
    'assets_vs_ledger': 'Accounting', 'intercompany_balances': 'Accounting', 'timesheets_vs_file': 'Outside Odoo',
    'budget_vs_actual': 'Accounting', 'trial_balance_file': 'Outside Odoo', 'channel_stock_file': 'Outside Odoo',
    'quants_vs_moves': 'Inventory', 'suspense_zero': 'Accounting', 'remote_invoices': 'Outside Odoo',
}
AREAS = ['Customers', 'Vendors', 'Bank and Cash', 'Accounting', 'Sales', 'Purchases', 'Inventory', 'Point of Sale',
         'Payroll and Expenses', 'Outside Odoo', 'Other']


class ReconTemplateOption(models.Model):
    _name = 'recon.template.option'
    _description = 'Reconciliation Template'
    _order = 'sequence, id'

    code = fields.Char(required=True, index=True)
    name = fields.Char(required=True, translate=True)
    summary = fields.Char(translate=True)
    area = fields.Char()
    sequence = fields.Integer()
    active = fields.Boolean(default=True)

    @api.model
    def _sync(self):
        """Keep one option per template that fits the installed apps."""
        sudo = self.sudo().with_context(active_test=False)
        existing = {o.code: o for o in sudo.search([])}
        seen = set()
        for code, name, func, summary in available_recipes(self.env):
            area = TEMPLATE_AREAS.get(code, 'Other')
            vals = {'name': name, 'summary': summary, 'area': area, 'active': True,
                    'sequence': AREAS.index(area) * 100 + len(seen) if area in AREAS else 9999}
            seen.add(code)
            if code in existing:
                existing[code].write(vals)
            else:
                sudo.create(dict(vals, code=code))
        sudo.search([('code', 'not in', list(seen))]).write({'active': False})


class ReconDataChoice(models.Model):
    _name = 'recon.data.choice'
    _description = 'Reconciliation Data Choice'
    _order = 'sequence, id'

    key = fields.Char(required=True, index=True)
    name = fields.Char(required=True, translate=True)
    area = fields.Char()
    help_text = fields.Char(translate=True)
    model = fields.Char()
    kind = fields.Selection([('flow', 'Movements'), ('balance', 'Balance')], default='flow')
    special = fields.Boolean()
    sequence = fields.Integer()
    active = fields.Boolean(default=True)
    amount_ids = fields.One2many('recon.data.amount', 'choice_id')
    per_keys = fields.Char(help='Comma separated keys of what this list can be compared per.')
    filter_keys = fields.Char()

    @api.model
    def _sync(self):
        sudo = self.sudo().with_context(active_test=False)
        existing = {c.key: c for c in sudo.search([])}
        choices = available_choices(self.env)
        for seq, (key, c) in enumerate(choices.items()):
            area = c['area']
            vals = {'name': c['label'], 'area': area, 'help_text': c['help'], 'model': c.get('model'),
                    'kind': c['kind'], 'special': bool(c.get('special')), 'active': True,
                    'sequence': (AREAS.index(area) if area in AREAS else 20) * 100 + seq,
                    'per_keys': ','.join(['total'] + list(c['per'])), 'filter_keys': ','.join(c['filters'])}
            rec = existing.get(key)
            if rec:
                rec.write(vals)
            else:
                rec = sudo.create(dict(vals, key=key))
            amounts = [(0, 0, {'name': label, 'path': path, 'sequence': i}) for i, (label, path) in enumerate(c['amounts'])]
            rec.amount_ids = [(5, 0, 0)] + amounts
        sudo.search([('key', 'not in', list(choices))]).write({'active': False})

    def _spec(self):
        self.ensure_one()
        return available_choices(self.env).get(self.key) or {}


class ReconDataPer(models.Model):
    _name = 'recon.data.per'
    _description = 'Reconciliation Compare Per'
    _order = 'sequence, id'

    key = fields.Char(required=True, index=True)
    name = fields.Char(required=True, translate=True)
    sequence = fields.Integer()

    @api.model
    def _sync(self):
        existing = {p.key: p for p in self.sudo().search([])}
        for seq, (key, label) in enumerate(PER):
            if key in existing:
                existing[key].write({'name': label, 'sequence': seq})
            else:
                self.sudo().create({'key': key, 'name': label, 'sequence': seq})


class ReconDataAmount(models.Model):
    _name = 'recon.data.amount'
    _description = 'Reconciliation Data Amount'
    _order = 'sequence, id'

    choice_id = fields.Many2one('recon.data.choice', required=True, ondelete='cascade')
    name = fields.Char(required=True, translate=True)
    path = fields.Char(required=True)
    sequence = fields.Integer()


SIDE_TYPES = [('model', 'Odoo'), ('file', 'File'), ('remote', 'Remote'), ('report', 'Report'), ('constant', 'Fixed'),
              ('custom', 'Custom')]


def _side_fields(letter, label):
    p = 'side%s_' % letter
    return {
        p + 'choice_id': fields.Many2one('recon.data.choice', string='%s List' % label,
                                         help='Where the numbers of the %s list come from.' % label.lower()),
        p + 'choice_key': fields.Char(related=p + 'choice_id.key', string='%s Choice Key' % label),
        p + 'choice_help': fields.Char(related=p + 'choice_id.help_text', string='%s List Help' % label),
        p + 'filter_keys': fields.Char(related=p + 'choice_id.filter_keys', string='%s Filter Keys' % label),
        p + 'choice_model': fields.Char(related=p + 'choice_id.model', string='%s Technical Model' % label),
        p + 'f_account': fields.Boolean(compute='_compute_flags', string='%s Filter Account' % label),
        p + 'f_journal': fields.Boolean(compute='_compute_flags', string='%s Filter Journal' % label),
        p + 'f_partner': fields.Boolean(compute='_compute_flags', string='%s Filter Partner' % label),
        p + 'f_product': fields.Boolean(compute='_compute_flags', string='%s Filter Product' % label),
        p + 'amount_id': fields.Many2one('recon.data.amount', string='%s Amount' % label,
                                         domain="[('choice_id', '=', %schoice_id)]" % p,
                                         help='Which number of this list is added up.'),
        p + 'account_ids': fields.Many2many('account.account', 'recon_assistant_%s_account_rel' % letter,
                                            string='%s Accounts' % label, help='Leave empty for all accounts.'),
        p + 'journal_ids': fields.Many2many('account.journal', 'recon_assistant_%s_journal_rel' % letter,
                                            string='%s Journals' % label, help='Leave empty for all journals.'),
        p + 'partner_ids': fields.Many2many('res.partner', 'recon_assistant_%s_partner_rel' % letter,
                                            string='%s Customers or Vendors' % label, help='Leave empty for all.'),
        p + 'product_ids': fields.Many2many('product.product', 'recon_assistant_%s_product_rel' % letter,
                                            string='%s Products' % label, help='Leave empty for all products.'),
        p + 'extra_domain': fields.Char(string='%s More Filters' % label, default='[]',
                                        help='Any extra condition, built with the usual Odoo filter editor.'),
        p + 'reverse': fields.Boolean(string='%s Opposite Sign' % label,
                                      help='Tick when this list shows the same amounts with the opposite sign, '
                                           'for example a payable balance that is negative while bills are positive.'),
        # file
        p + 'file_data': fields.Binary(string='%s File' % label),
        p + 'file_name': fields.Char(string='%s File Name' % label),
        p + 'file_columns': fields.Char(compute='_compute_columns', string='%s Columns in the File' % label),
        p + 'col_date': fields.Char(string='%s Date Column' % label, help='Title of the date column. Leave empty if none.'),
        p + 'col_per': fields.Char(string='%s Compare Per Column' % label,
                                   help='Title of the column with the account, customer, product... Leave empty for a total.'),
        p + 'col_amount': fields.Char(string='%s Amount Column' % label, help='Title of the column with the number.'),
        p + 'debit_credit': fields.Boolean(string='%s Debit and Credit Columns' % label,
                                           help='Tick when the file has a debit column and a credit column instead of one amount.'),
        p + 'col_debit': fields.Char(string='%s Debit Column' % label),
        p + 'col_credit': fields.Char(string='%s Credit Column' % label),
        # other database
        p + 'remote_url': fields.Char(string='%s Database URL' % label, help='For example https://mycompany.odoo.com'),
        p + 'remote_db': fields.Char(string='%s Database Name' % label),
        p + 'remote_login': fields.Char(string='%s Login' % label),
        p + 'remote_key': fields.Char(string='%s API Key' % label, help='An API key of that user (Preferences, Account Security).'),
        p + 'remote_model': fields.Char(string='%s Remote Model' % label, default='account.move', help='Technical name, for example account.move'),
        # report
        p + 'report_id': fields.Many2one('account.report', string='%s Report' % label),
        p + 'report_codes': fields.Char(string='%s Report Line Codes' % label, help='Codes of the report lines, for example TA'),
        # constant
        p + 'constant': fields.Float(string='%s Expected Amount' % label),
        # custom
        p + 'model_id': fields.Many2one('ir.model', string='%s Model' % label, ondelete='cascade',
                                        domain="[('transient', '=', False)]"),
        p + 'model_name': fields.Char(related=p + 'model_id.model', string='%s Model Name' % label),
        p + 'custom_date': fields.Char(string='%s Date Field' % label),
        p + 'custom_per': fields.Char(string='%s Compare Per Field' % label),
        p + 'custom_amount': fields.Char(string='%s Amount Field' % label),
    }


class ReconAssistant(models.TransientModel):
    _name = 'recon.assistant'
    _description = 'New Reconciliation'

    step = fields.Selection([('start', 'What'), ('template', 'Template'), ('first', 'First List'),
                             ('second', 'Second List'), ('per', 'Compare Per'), ('finish', 'Finish')],
                            default='start', required=True)
    path = fields.Selection([('template', 'Use a ready-made check'), ('custom', 'Build my own')],
                            default='template', required=True, string='How do you want to start?')
    area = fields.Selection([(a, a) for a in AREAS], string='Area',
                            help='Narrow the list of ready-made checks.')
    template_id = fields.Many2one('recon.template.option', string='Ready-Made Check')
    template_summary = fields.Char(related='template_id.summary', string='What It Does')
    company_id = fields.Many2one('res.company', default=lambda self: self.env.company, required=True)

    per = fields.Selection(PER, string='Compare Per', default='total',
                           help='How the two lists are lined up before they are compared.')
    per_options = fields.Char(compute='_compute_per_options', string='Possible Choices')
    per_id = fields.Many2one('recon.data.per', string='Compare Per Choice', compute='_compute_per_id', store=True,
                             readonly=False, domain="[('id', 'in', per_allowed_ids)]",
                             help='How the two lists are lined up before they are compared.')
    per_allowed_ids = fields.Many2many('recon.data.per', compute='_compute_per_options', string='Allowed Compare Per')
    name = fields.Char(string='Name')
    period_preset = fields.Selection(PERIOD_PRESETS, string='Period', default='last_month', required=True)
    date_from = fields.Date(string='From')
    date_to = fields.Date(string='To')
    period_mode = fields.Selection([('period', 'What happened during the period'),
                                    ('as_of', 'Balances at the end of the period'),
                                    ('none', 'All dates')], string='Compare', default='period', required=True)
    allowed_difference = fields.Float(string='Allowed Difference',
                                      default=lambda self: self.env.company.recon_allowed_difference,
                                      help='Differences up to this amount count as matching (rounding).')
    sentence = fields.Html(compute='_compute_sentence', string='Summary', sanitize=False)

    locals().update(_side_fields('a', 'First'))
    locals().update(_side_fields('b', 'Second'))

    @api.model
    def action_open(self):
        self.env['recon.template.option']._sync()
        self.env['recon.data.choice']._sync()
        self.env['recon.data.per']._sync()
        return {'type': 'ir.actions.act_window', 'res_model': 'recon.assistant', 'view_mode': 'form',
                'target': 'new', 'name': self.env._('New Reconciliation'),
                'views': [(self.env.ref('prisma_reconcile.view_recon_assistant_form').id, 'form')]}

    # ---------- computes ----------
    @api.depends('sidea_file_data', 'sideb_file_data', 'sidea_file_name', 'sideb_file_name')
    def _compute_columns(self):
        for rec in self:
            for letter in ('a', 'b'):
                data = rec['side%s_file_data' % letter]
                cols = False
                if data:
                    try:
                        src = self.env['recon.source'].new({'source_type': 'file', 'file_data': data, 'name': 'file',
                                                            'file_name': rec['side%s_file_name' % letter] or 'file.csv'})
                        header, _rows = src._read_file(limit=3)
                        cols = ', '.join(str(h) for h in header if h)
                    except Exception:
                        cols = self.env._('The file could not be read. Use CSV or Excel.')
                rec['side%s_file_columns' % letter] = cols

    @api.depends('sidea_choice_id', 'sideb_choice_id')
    def _compute_flags(self):
        for rec in self:
            for letter in ('a', 'b'):
                keys = (rec['side%s_filter_keys' % letter] or '').split(',')
                for key in ('account', 'journal', 'partner', 'product'):
                    rec['side%s_f_%s' % (letter, key)] = key in keys

    def _side_kind(self, letter):
        key = self['side%s_choice_key' % letter]
        if key in ('file', 'remote', 'report', 'constant', 'custom'):
            return key
        return 'model' if key else False

    @api.depends('per')
    def _compute_per_id(self):
        pers = {p.key: p for p in self.env['recon.data.per'].search([])}
        for rec in self:
            rec.per_id = pers.get(rec.per or 'total')

    @api.onchange('per_id')
    def _onchange_per_id(self):
        if self.per_id:
            self.per = self.per_id.key

    @api.depends('sidea_choice_id', 'sideb_choice_id')
    def _compute_per_options(self):
        labels = dict(PER)
        pers = self.env['recon.data.per'].search([])
        for rec in self:
            allowed = None
            for letter in ('a', 'b'):
                choice = rec['side%s_choice_id' % letter]
                if choice and not choice.special:
                    k = set((choice.per_keys or '').split(','))
                    allowed = k if allowed is None else allowed & k
            rec.per_allowed_ids = pers if allowed is None else pers.filtered(lambda p: p.key in allowed)
            keys = None
            for letter in ('a', 'b'):
                choice = rec['side%s_choice_id' % letter]
                if choice and not choice.special:
                    k = set((choice.per_keys or '').split(','))
                    keys = k if keys is None else keys & k
            if keys is None:
                rec.per_options = False
            else:
                rec.per_options = ', '.join(labels[k] for k, _l in PER if k in keys)

    @api.depends('path', 'template_id', 'sidea_choice_id', 'sideb_choice_id', 'sidea_amount_id', 'sideb_amount_id',
                 'per', 'period_preset', 'period_mode', 'sidea_file_name', 'sideb_file_name')
    def _compute_sentence(self):
        periods = dict(PERIOD_PRESETS)
        for rec in self:
            if rec.path == 'template':
                rec.sentence = rec.template_id and '<p>%s</p>' % (rec.template_id.summary or rec.template_id.name) or False
                continue
            parts = []
            for letter in ('a', 'b'):
                choice = rec['side%s_choice_id' % letter]
                amount = rec['side%s_amount_id' % letter]
                text = choice.name if choice else '…'
                if amount:
                    text += ' (%s)' % amount.name.lower()
                parts.append('<b>%s</b>' % text)
            per = dict(PER).get(rec.per, '')
            per_text = '' if rec.per == 'total' else ' per <b>%s</b>' % per.lower()
            rec.sentence = '<p>Compare %s with %s%s, for <b>%s</b>.</p>' % (
                parts[0], parts[1], per_text, periods.get(rec.period_preset, '').lower())

    # ---------- onchanges ----------
    @api.onchange('area')
    def _onchange_area(self):
        if self.template_id and self.area and self.template_id.area != self.area:
            self.template_id = False

    GUESS = {
        'date': ('date', 'posting date', 'transaction date', 'value date', 'invoice date', 'datum', 'fecha'),
        'per': ('account', 'account code', 'code', 'customer', 'vendor', 'partner', 'product', 'sku', 'reference',
                'internal reference', 'item', 'employee', 'name'),
        'amount': ('amount', 'balance', 'total', 'value', 'net', 'quantity', 'qty', 'on hand', 'hours'),
        'debit': ('debit', 'dr', 'debit amount'),
        'credit': ('credit', 'cr', 'credit amount'),
    }

    def _guess_columns(self, letter):
        p = 'side%s_' % letter
        if not self[p + 'file_data']:
            return
        try:
            src = self.env['recon.source'].new({'source_type': 'file', 'file_data': self[p + 'file_data'], 'name': 'file',
                                                'file_name': self[p + 'file_name'] or 'file.csv'})
            header = [str(h) for h in src._read_file(limit=3)[0] if h]
        except Exception:
            return
        lower = {h.strip().lower(): h for h in header}

        def find(kind):
            for word in self.GUESS[kind]:
                if word in lower:
                    return lower[word]
            for word in self.GUESS[kind]:
                for low, original in lower.items():
                    if word in low:
                        return original
            return False
        debit, credit = find('debit'), find('credit')
        self[p + 'col_date'] = self[p + 'col_date'] or find('date')
        self[p + 'col_per'] = self[p + 'col_per'] or find('per')
        if debit and credit:
            self[p + 'debit_credit'] = True
            self[p + 'col_debit'] = self[p + 'col_debit'] or debit
            self[p + 'col_credit'] = self[p + 'col_credit'] or credit
        else:
            self[p + 'col_amount'] = self[p + 'col_amount'] or find('amount')

    @api.onchange('sidea_file_data')
    def _onchange_file_a(self):
        self._guess_columns('a')

    @api.onchange('sideb_file_data')
    def _onchange_file_b(self):
        self._guess_columns('b')

    @api.onchange('sidea_choice_id')
    def _onchange_choice_a(self):
        self.sidea_amount_id = self.sidea_choice_id.amount_ids[:1]

    @api.onchange('sideb_choice_id')
    def _onchange_choice_b(self):
        self.sideb_amount_id = self.sideb_choice_id.amount_ids[:1]

    # ---------- navigation ----------
    def _reopen(self):
        return {'type': 'ir.actions.act_window', 'res_model': 'recon.assistant', 'res_id': self.id, 'view_mode': 'form',
                'target': 'new', 'name': self.env._('New Reconciliation'),
                'views': [(self.env.ref('prisma_reconcile.view_recon_assistant_form').id, 'form')]}

    def _check_side(self, letter):
        word = self.env._('first') if letter == 'a' else self.env._('second')
        kind = self._side_kind(letter)
        if not kind:
            raise UserError(self.env._('Choose where the %s list comes from.', word))
        p = 'side%s_' % letter
        if kind == 'model' and not self[p + 'amount_id']:
            raise UserError(self.env._('Choose which amount of the %s list is added up.', word))
        if kind == 'file':
            if not self[p + 'file_data']:
                raise UserError(self.env._('Upload the file of the %s list.', word))
            if self[p + 'debit_credit'] and not (self[p + 'col_debit'] and self[p + 'col_credit']):
                raise UserError(self.env._('Type the titles of the debit and credit columns of the %s list.', word))
            if not self[p + 'debit_credit'] and not self[p + 'col_amount']:
                raise UserError(self.env._('Type the title of the amount column of the %s list.', word))
        if kind == 'remote' and not all(self[p + f] for f in ('remote_url', 'remote_db', 'remote_login', 'remote_key')):
            raise UserError(self.env._('Fill in the URL, database, login and API key of the %s list.', word))
        if kind == 'report' and not self[p + 'report_id']:
            raise UserError(self.env._('Choose the report of the %s list.', word))
        if kind == 'custom' and not (self[p + 'model_id'] and self[p + 'custom_amount']):
            raise UserError(self.env._('Choose the model and the amount field of the %s list.', word))

    def action_next(self):
        self.ensure_one()
        if self.per_id and self.per_id.key != self.per:
            self.per = self.per_id.key
        if self.step == 'start':
            self.step = 'template' if self.path == 'template' else 'first'
        elif self.step == 'template':
            if not self.template_id:
                raise UserError(self.env._('Choose a ready-made check.'))
            return self.action_create()
        elif self.step == 'first':
            self._check_side('a')
            self.step = 'second'
        elif self.step == 'second':
            self._check_side('b')
            self.step = 'per'
            kinds = {self.sidea_choice_id.kind, self.sideb_choice_id.kind}
            self.period_mode = 'as_of' if 'balance' in kinds and 'flow' not in kinds else 'period'
        elif self.step == 'per':
            self._check_per()
            self.step = 'finish'
            if not self.name:
                self.name = '%s vs %s' % (self.sidea_choice_id.name, self.sideb_choice_id.name)
        return self._reopen()

    def action_back(self):
        self.ensure_one()
        order = ['start', 'first', 'second', 'per', 'finish']
        if self.step == 'template':
            self.step = 'start'
        elif self.step in order and self.step != 'start':
            self.step = order[order.index(self.step) - 1]
        return self._reopen()

    def _check_per(self):
        if self.per == 'total':
            return
        labels = dict(PER)
        for letter in ('a', 'b'):
            choice = self['side%s_choice_id' % letter]
            if choice.special:
                if choice.key == 'file' and self.per != 'month' and not self['side%s_col_per' % letter]:
                    raise UserError(self.env._('Type the title of the column to compare per in the file of the %s list (step back).',
                                               self.env._('first') if letter == 'a' else self.env._('second')))
                continue
            if self.per not in (choice.per_keys or '').split(','):
                raise UserError(self.env._('"%(list)s" cannot be compared per %(per)s. Possible choices: %(options)s.',
                                           list=choice.name, per=labels[self.per].lower(), options=self.per_options))

    # ---------- create ----------
    def _side_vals(self, letter):
        p = 'side%s_' % letter
        s = 'side_%s_' % letter
        kind = self._side_kind(letter)
        choice = self[p + 'choice_id']
        vals = {s + 'name': choice.name, s + 'sign': 'reverse' if self[p + 'reverse'] else 'keep'}
        if kind == 'model':
            spec = choice._spec()
            domain = Domain(spec.get('domain') or [])
            for key, path in (spec.get('filters') or {}).items():
                recs = self[p + {'account': 'account_ids', 'journal': 'journal_ids', 'partner': 'partner_ids',
                                 'product': 'product_ids'}[key]]
                if recs:
                    domain &= Domain(path, 'in', recs.ids)
            extra = self[p + 'extra_domain']
            if extra and extra.strip() not in ('', '[]'):
                domain &= Domain(literal_eval(extra))
            per_path = False if self.per in ('total', 'month') else spec['per'].get(self.per)
            other = 'b' if letter == 'a' else 'a'
            if per_path and self._side_kind(other) in ('file', 'remote', 'report'):
                per_path = self._text_path(spec['model'], per_path)
            vals.update({s + 'kind': 'model', s + 'model_id': self.env['ir.model']._get(spec['model']).id,
                         s + 'domain': str(list(domain)), s + 'date_field': spec.get('date') or False,
                         s + 'match_field': per_path, s + 'amount_field': self[p + 'amount_id'].path})
        elif kind == 'custom':
            vals.update({s + 'kind': 'model', s + 'model_id': self[p + 'model_id'].id, s + 'domain': self[p + 'extra_domain'] or '[]',
                         s + 'date_field': self[p + 'custom_date'] or False,
                         s + 'match_field': False if self.per in ('total', 'month') else self[p + 'custom_per'] or False,
                         s + 'amount_field': self[p + 'custom_amount'], s + 'name': self[p + 'model_id'].name})
        elif kind == 'file':
            debit_credit = self[p + 'debit_credit']
            vals.update({s + 'kind': 'file', s + 'file_data': base64.b64encode(binary_bytes(self[p + 'file_data'])).decode(),
                         s + 'file_name': self[p + 'file_name'],
                         s + 'name': self[p + 'file_name'] or choice.name, s + 'date_field': self[p + 'col_date'] or False,
                         s + 'match_field': False if self.per in ('total', 'month') else self[p + 'col_per'] or False,
                         s + 'amount_field': self[p + 'col_debit'] if debit_credit else self[p + 'col_amount']})
            if debit_credit:
                d, c = (self[p + 'col_debit'] or '').strip(), (self[p + 'col_credit'] or '').strip()
                vals[s + 'amount_field'] = d
                vals[s + 'formula'] = '(%s or 0) - (%s or 0)' % (column_identifier(d), column_identifier(c))
        elif kind == 'remote':
            vals.update({s + 'kind': 'remote', s + 'date_field': self[p + 'custom_date'] or False,
                         s + 'match_field': False if self.per in ('total', 'month') else self[p + 'custom_per'] or False,
                         s + 'amount_field': self[p + 'custom_amount'] or 'amount_total'})
        elif kind == 'report':
            vals.update({s + 'kind': 'report', s + 'report_id': self[p + 'report_id'],
                         s + 'report_codes': self[p + 'report_codes']})
        elif kind == 'constant':
            vals.update({s + 'kind': 'constant', s + 'constant': self[p + 'constant']})
        return vals

    TEXT_FIELDS = ('code', 'default_code', 'complete_name', 'name')

    def _text_path(self, model, path):
        """Match a record by what a file holds: account code, product reference, name."""
        Model = self.env[model]
        if path == 'id':
            return 'name' if 'name' in Model._fields else path
        field = Model._fields.get(path)
        if not field or field.type != 'many2one':
            return path
        target = self.env[field.comodel_name]._fields
        for name in self.TEXT_FIELDS:
            if name in target and (name != 'default_code' or field.comodel_name.startswith('product')):
                return '%s.%s' % (path, name)
        return path

    def _after_create(self, comp):
        """Settings the one-screen fields do not hold: remote connection, debit and credit file columns."""
        for letter, src in (('a', comp.side_a_id), ('b', comp.side_b_id)):
            p = 'side%s_' % letter
            kind = self._side_kind(letter)
            if kind == 'remote':
                src.write({'remote_url': self[p + 'remote_url'], 'remote_db': self[p + 'remote_db'],
                           'remote_login': self[p + 'remote_login'], 'remote_key': self[p + 'remote_key'],
                           'remote_model': self[p + 'remote_model'] or 'account.move'})

    def action_create(self, run=True):
        self.ensure_one()
        if self.per_id and self.per_id.key != self.per:
            self.per = self.per_id.key
        if self.path == 'template':
            if not self.template_id:
                raise UserError(self.env._('Choose a ready-made check.'))
            funcs = {code: func for code, _n, func, _m, _s in RECIPES}
            data = funcs[self.template_id.code](self.env, self.company_id)
            data['recipe_code'] = self.template_id.code
            comp = self.env['recon.comparison']._import_dict(data, {'company_ids': [(6, 0, self.company_id.ids)]})
            comp.write({'period_preset': self.period_preset, 'date_from': self.date_from, 'date_to': self.date_to})
        else:
            self._check_side('a')
            self._check_side('b')
            self._check_per()
            vals = {'name': self.name or '%s vs %s' % (self.sidea_choice_id.name, self.sideb_choice_id.name),
                    'period_preset': self.period_preset, 'date_from': self.date_from, 'date_to': self.date_to,
                    'period_mode': self.period_mode, 'company_ids': [(6, 0, self.company_id.ids)],
                    'match_label': False if self.per in ('total', 'month') else dict(PER)[self.per],
                    'number_label': self.sidea_amount_id.name or self.sideb_amount_id.name or False,
                    'allowed_difference': self.allowed_difference,
                    'date_grouping': 'month' if self.per == 'month' else 'none'}
            vals.update(self._side_vals('a'))
            vals.update(self._side_vals('b'))
            comp = self.env['recon.comparison'].create(vals)
            self._after_create(comp)
        if not run:
            return {'type': 'ir.actions.act_window', 'res_model': 'recon.comparison', 'res_id': comp.id,
                    'view_mode': 'form', 'views': [(False, 'form')]}
        return comp.action_run()

    def action_create_only(self):
        return self.action_create(run=False)
