import json
import logging

from odoo import _, api, fields, models
from odoo.exceptions import UserError

from ..lib.client import QboError, ref

_logger = logging.getLogger(__name__)

# QuickBooks account type -> Odoo account type, used when accounts are created on either side
ACCOUNT_TYPES = {
    'Bank': 'asset_cash',
    'Accounts Receivable': 'asset_receivable',
    'Other Current Asset': 'asset_current',
    'Fixed Asset': 'asset_fixed',
    'Other Asset': 'asset_non_current',
    'Accounts Payable': 'liability_payable',
    'Credit Card': 'liability_credit_card',
    'Other Current Liability': 'liability_current',
    'Long Term Liability': 'liability_non_current',
    'Equity': 'equity',
    'Income': 'income',
    'Other Income': 'income_other',
    'Cost of Goods Sold': 'expense_direct_cost',
    'Expense': 'expense',
    'Other Expense': 'expense',
}
# Odoo account type -> (QuickBooks AccountType, AccountSubType) for accounts made in QuickBooks
ODOO_TO_QBO = {
    'asset_cash': ('Bank', 'Checking'),
    'asset_receivable': ('Accounts Receivable', 'AccountsReceivable'),
    'asset_current': ('Other Current Asset', 'OtherCurrentAssets'),
    'asset_prepayments': ('Other Current Asset', 'PrepaidExpenses'),
    'asset_fixed': ('Fixed Asset', 'MachineryAndEquipment'),
    'asset_non_current': ('Other Asset', 'OtherLongTermAssets'),
    'liability_payable': ('Accounts Payable', 'AccountsPayable'),
    'liability_credit_card': ('Credit Card', 'CreditCard'),
    'liability_current': ('Other Current Liability', 'OtherCurrentLiabilities'),
    'liability_non_current': ('Long Term Liability', 'OtherLongTermLiabilities'),
    'equity': ('Equity', 'OwnersEquity'),
    'equity_unaffected': ('Equity', 'RetainedEarnings'),
    'income': ('Income', 'SalesOfProductIncome'),
    'income_other': ('Other Income', 'OtherMiscellaneousIncome'),
    'expense': ('Expense', 'OtherMiscellaneousServiceCost'),
    'expense_depreciation': ('Other Expense', 'Depreciation'),
    'expense_direct_cost': ('Cost of Goods Sold', 'SuppliesMaterialsCogs'),
}


class QboMapMixin(models.AbstractModel):
    _name = 'qbo.map.mixin'
    _description = 'QuickBooks list entry'
    _order = 'name'

    connection_id = fields.Many2one('qbo.connection', 'QuickBooks company', required=True, ondelete='cascade',
                                    index=True,
                                    help='The QuickBooks company this record belongs to.')
    company_id = fields.Many2one(related='connection_id.company_id', store=True)
    qbo_id = fields.Char('QuickBooks ID', required=True, index=True, help='ID of the record in QuickBooks.')
    name = fields.Char('QuickBooks name', required=True, help='Name in QuickBooks.')
    active_in_qbo = fields.Boolean('Active in QuickBooks', default=True, help='The record is active in QuickBooks.')
    is_mapped = fields.Boolean('Mapped', compute='_compute_mapped', store=True, help='An Odoo record is chosen for it.')
    raw = fields.Text('As read', readonly=True, help='The record as read from QuickBooks, as JSON.')

    def _compute_mapped(self):
        for rec in self:
            rec.is_mapped = False

    @api.model
    def _upsert(self, connection, rows, values):
        """Create or update the entries read from QuickBooks; returns the new ones."""
        existing = {r.qbo_id: r for r in self.with_context(active_test=False).search(
            [('connection_id', '=', connection.id)])}
        seen = set()
        new = self.browse()
        for row in rows:
            qbo_id = str(row.get('Id'))
            seen.add(qbo_id)
            vals = dict(values(row), active_in_qbo=row.get('Active', True) is not False,
                        raw=json.dumps(row)[:20000])
            if qbo_id in existing:
                existing[qbo_id].write(vals)
            else:
                new |= self.create(dict(vals, connection_id=connection.id, qbo_id=qbo_id))
        gone = [rec for key, rec in existing.items() if key not in seen and rec.active_in_qbo]
        for rec in gone:
            rec.active_in_qbo = False
        return new

    @api.model
    def by_qbo(self, connection, qbo_id):
        if not qbo_id:
            return self.browse()
        return self.search([('connection_id', '=', connection.id), ('qbo_id', '=', str(qbo_id))], limit=1)


class QboAccountMap(models.Model):
    _name = 'qbo.account.map'
    _inherit = 'qbo.map.mixin'
    _description = 'QuickBooks Account'
    _order = 'classification, number, name'

    number = fields.Char('Number', help='Account number in QuickBooks.')
    full_name = fields.Char('Full name', help='Name with parent accounts, for example Expenses:Rent.')
    account_type = fields.Char('QuickBooks type',
                               help='QuickBooks account type, for example Bank or Accounts Receivable.')
    sub_type = fields.Char('Detail type', help='QuickBooks detail type of the account.')
    classification = fields.Char('Class', help='Asset, liability, equity, revenue or expense.')
    currency_code = fields.Char('Currency', help='Currency of the account.')
    balance = fields.Float('QuickBooks balance', digits=(16, 2), help='Balance in QuickBooks when last read.')
    account_id = fields.Many2one('account.account', 'Odoo account', index=True,
                                 domain="[('company_ids', 'in', company_id)]",
                                 help='Odoo account that stands for it.')
    extra_account_ids = fields.Many2many('account.account', 'qbo_account_map_extra_rel', 'map_id', 'account_id',
                                         'Also these Odoo accounts',
                                         domain="[('company_ids', 'in', company_id)]",
                                         help='Odoo often has more accounts than QuickBooks: these Odoo accounts are '
                                              'sent to this QuickBooks account too. Reading from QuickBooks uses the '
                                              'main Odoo account.')
    odoo_type = fields.Char(compute='_compute_odoo_type',
                            help='Odoo account type a new account gets when made from this one.')

    @api.depends('account_id')
    def _compute_mapped(self):
        for rec in self:
            rec.is_mapped = bool(rec.account_id)

    def _compute_odoo_type(self):
        for rec in self:
            rec.odoo_type = ACCOUNT_TYPES.get(rec.account_type or '', '')

    @api.model
    def refresh(self, connection, client):
        rows = list(client.query('SELECT * FROM Account', 'Account'))
        new = self._upsert(connection, rows, lambda r: {
            'name': r.get('Name'), 'number': r.get('AcctNum') or False, 'full_name': r.get('FullyQualifiedName'),
            'account_type': r.get('AccountType'), 'sub_type': r.get('AccountSubType'),
            'classification': r.get('Classification'), 'currency_code': (r.get('CurrencyRef') or {}).get('value'),
            'balance': float(r.get('CurrentBalance') or 0.0)})
        new.auto_map()
        if connection.import_create_accounts:
            new.filtered(lambda m: not m.account_id and m.active_in_qbo).action_create_odoo()
        return len(rows)

    def auto_map(self):
        for rec in self.filtered(lambda m: not m.account_id):
            company = rec.connection_id.company_id
            Account = self.env['account.account'].with_company(company)
            domain = [('company_ids', 'in', company.id)]
            account = Account.browse()
            if rec.number:
                account = Account.search(domain + [('code', '=', rec.number)], limit=1)
            if not account:
                account = Account.search(domain + [('name', '=ilike', rec.name)], limit=1)
            if not account and rec.account_type == 'Accounts Receivable' and not rec.currency_code_other():
                account = company.partner_id.with_company(company).property_account_receivable_id
            if not account and rec.account_type == 'Accounts Payable' and not rec.currency_code_other():
                account = company.partner_id.with_company(company).property_account_payable_id
            if not account and rec.sub_type == 'UndepositedFunds':
                bank = self.env['account.journal'].search([('type', '=', 'bank'), ('company_id', '=', company.id)],
                                                          limit=1)
                account = bank.inbound_payment_method_line_ids[:1].payment_account_id
            if account:
                rec.account_id = account

    def currency_code_other(self):
        self.ensure_one()
        home = self.connection_id.home_currency_id or self.connection_id.company_id.currency_id
        return bool(self.currency_code and self.currency_code != home.name)

    def action_auto_map(self):
        self.auto_map()
        return True

    def action_create_odoo(self):
        """Make the Odoo accounts that are missing, with the matching type."""
        for rec in self.filtered(lambda m: not m.account_id):
            company = rec.connection_id.company_id
            code = rec.number or f'QB{rec.qbo_id}'
            Account = self.env['account.account'].with_company(company)
            if Account.search_count([('company_ids', 'in', company.id), ('code', '=', code)]):
                code = f'{code}.{rec.qbo_id}'
            vals = {'name': rec.name, 'code': code, 'account_type': ACCOUNT_TYPES.get(rec.account_type, 'expense'),
                    'company_ids': [(6, 0, company.ids)]}
            if vals['account_type'] in ('asset_receivable', 'liability_payable'):
                vals['reconcile'] = True
            rec.account_id = Account.create(vals)
        return True

    @api.model
    def for_account(self, connection, account, required=True):
        """QuickBooks account ID for an Odoo account."""
        entry = self.search([('connection_id', '=', connection.id), ('account_id', '=', account.id),
                             ('active_in_qbo', '=', True)], limit=1) or \
            self.search([('connection_id', '=', connection.id), ('extra_account_ids', 'in', account.id),
                         ('active_in_qbo', '=', True)], limit=1)
        if not entry and required:
            from .qbo_job import JobError
            raise JobError(_('The Odoo account %s is not mapped to a QuickBooks account.', account.display_name),
                           'not_mapped')
        return entry.qbo_id if entry else None

    @api.model
    def export_account(self, connection, account):
        """Make the account in QuickBooks and map it."""
        qbo_type, sub_type = ODOO_TO_QBO.get(account.account_type, ('Expense', 'OtherMiscellaneousServiceCost'))
        payload = {'Name': account.name[:100], 'AccountType': qbo_type, 'AccountSubType': sub_type}
        if account.code:
            payload['AcctNum'] = account.code[:20]
        data = connection._client().create('Account', payload)
        entry = self.create({'connection_id': connection.id, 'qbo_id': str(data['Id']), 'name': data.get('Name'),
                             'number': data.get('AcctNum'), 'account_type': data.get('AccountType'),
                             'sub_type': data.get('AccountSubType'), 'classification': data.get('Classification'),
                             'account_id': account.id})
        return entry


class QboTaxMap(models.Model):
    _name = 'qbo.tax.map'
    _inherit = 'qbo.map.mixin'
    _description = 'QuickBooks Tax Code'

    description = fields.Char(help='Description of the tax code in QuickBooks.')
    taxable = fields.Boolean(help='The tax code charges tax.')
    pseudo = fields.Boolean('US taxable flag', help='TAX and NON: the US marks for taxable and not taxable lines.')
    sale_rate = fields.Float('Sales rate (%)', digits=(8, 4), help='Total sales rate of the code.')
    purchase_rate = fields.Float('Purchase rate (%)', digits=(8, 4), help='Total purchase rate of the code.')
    sale_rates_json = fields.Text(readonly=True, help='Sales rates of the code, as read.')
    purchase_rates_json = fields.Text(readonly=True, help='Purchase rates of the code, as read.')
    rates_label = fields.Char('Rates', help='Rates of the code, shown in lists.')
    sale_tax_ids = fields.Many2many('account.tax', 'qbo_tax_map_sale_rel', 'map_id', 'tax_id', 'Odoo sales taxes',
                                    domain="[('type_tax_use', '=', 'sale'), ('company_id', '=', company_id)]",
                                    help='Odoo sales taxes this code stands for.')
    purchase_tax_ids = fields.Many2many('account.tax', 'qbo_tax_map_purchase_rel', 'map_id', 'tax_id',
                                        'Odoo purchase taxes',
                                        domain="[('type_tax_use', '=', 'purchase'), ('company_id', '=', company_id)]",
                                        help='Odoo purchase taxes this code stands for.')
    no_tax = fields.Boolean('Use for lines without tax', help='This code is sent on lines that have no tax.')

    @api.depends('sale_tax_ids', 'purchase_tax_ids', 'no_tax')
    def _compute_mapped(self):
        for rec in self:
            rec.is_mapped = bool(rec.sale_tax_ids or rec.purchase_tax_ids or rec.no_tax)

    @api.model
    def refresh(self, connection, client):
        rates = {str(r['Id']): r for r in client.query('SELECT * FROM TaxRate', 'TaxRate')}
        codes = list(client.query('SELECT * FROM TaxCode', 'TaxCode'))

        def rate_list(code, key):
            details = ((code.get(key) or {}).get('TaxRateDetail')) or []
            out = []
            for detail in details:
                rid = str((detail.get('TaxRateRef') or {}).get('value'))
                rate = rates.get(rid, {})
                out.append({'id': rid, 'name': rate.get('Name') or (detail.get('TaxRateRef') or {}).get('name'),
                            'rate': float(rate.get('RateValue') or 0.0), 'agency': (rate.get('AgencyRef') or {})
                            .get('value')})
            return out

        def values(code):
            sale = rate_list(code, 'SalesTaxRateList')
            purchase = rate_list(code, 'PurchaseTaxRateList')
            label = ', '.join(f"{r['name']} {r['rate']:g}%" for r in sale + purchase if r.get('name'))
            return {'name': code.get('Name'), 'description': code.get('Description'),
                    'taxable': bool(code.get('Taxable')), 'pseudo': code.get('Id') in ('TAX', 'NON'),
                    'sale_rate': sum(r['rate'] for r in sale), 'purchase_rate': sum(r['rate'] for r in purchase),
                    'sale_rates_json': json.dumps(sale), 'purchase_rates_json': json.dumps(purchase),
                    'rates_label': label}
        new = self._upsert(connection, codes, values)
        new.auto_map()
        return len(codes)

    def auto_map(self):
        for rec in self.filtered(lambda m: not m.is_mapped):
            company = rec.connection_id.company_id
            Tax = self.env['account.tax'].with_company(company)
            if rec.qbo_id == 'NON':
                rec.no_tax = True
                continue
            if rec.qbo_id == 'TAX':
                rec.sale_tax_ids = Tax.search([('company_id', '=', company.id), ('type_tax_use', '=', 'sale'),
                                               ('amount', '>', 0), ('amount_type', '=', 'percent')])
                continue
            if rec.sale_rates_json and json.loads(rec.sale_rates_json):
                rec.sale_tax_ids = Tax.search([('company_id', '=', company.id), ('type_tax_use', '=', 'sale'),
                                               ('amount_type', '=', 'percent'),
                                               ('amount', '=', round(rec.sale_rate, 4))], limit=1)
            if rec.purchase_rates_json and json.loads(rec.purchase_rates_json):
                rec.purchase_tax_ids = Tax.search([('company_id', '=', company.id), ('type_tax_use', '=', 'purchase'),
                                                   ('amount_type', '=', 'percent'),
                                                   ('amount', '=', round(rec.purchase_rate, 4))], limit=1)
            if not rec.is_mapped and not rec.taxable and rec.sale_rate == 0 and rec.purchase_rate == 0 \
                    and not rec.pseudo:
                rec.no_tax = True

    def action_auto_map(self):
        self.auto_map()
        return True

    def action_create_odoo(self):
        """Make Odoo taxes for codes that have rates but no Odoo tax."""
        for rec in self:
            company = rec.connection_id.company_id
            group = self.env['account.tax.group'].search([('company_id', '=', company.id)], limit=1)
            for use, rate, field in (('sale', rec.sale_rate, 'sale_tax_ids'),
                                     ('purchase', rec.purchase_rate, 'purchase_tax_ids')):
                if rec[field] or not rate:
                    continue
                vals = {'name': f'{rec.name} ({_("sales") if use == "sale" else _("purchases")})',
                        'amount': rate, 'amount_type': 'percent', 'type_tax_use': use, 'company_id': company.id}
                if group:
                    vals['tax_group_id'] = group.id
                rec[field] = self.env['account.tax'].with_company(company).create(vals)
        return True

    @api.model
    def for_taxes(self, connection, taxes, use):
        """The QuickBooks tax code for a set of Odoo taxes on one line."""
        field = 'sale_tax_ids' if use == 'sale' else 'purchase_tax_ids'
        entries = self.search([('connection_id', '=', connection.id), ('active_in_qbo', '=', True)])
        if not taxes:
            empty = entries.filtered('no_tax')[:1]
            return empty
        exact = entries.filtered(lambda e: e[field] and set(e[field].ids) == set(taxes.ids))[:1]
        if exact:
            return exact
        return entries.filtered(lambda e: e[field] and set(taxes.ids) <= set(e[field].ids))[:1]

    def rates(self, use):
        self.ensure_one()
        text = self.sale_rates_json if use == 'sale' else self.purchase_rates_json
        return json.loads(text or '[]')


class QboTermMap(models.Model):
    _name = 'qbo.term.map'
    _inherit = 'qbo.map.mixin'
    _description = 'QuickBooks Term'

    due_days = fields.Integer(help='Days until the invoice is due.')
    discount_percent = fields.Float(digits=(6, 2), help='Early payment discount.')
    discount_days = fields.Integer(help='Days in which the early payment discount applies.')
    payment_term_id = fields.Many2one('account.payment.term', 'Odoo payment term',
                                      help='Odoo payment term that stands for it.')

    @api.depends('payment_term_id')
    def _compute_mapped(self):
        for rec in self:
            rec.is_mapped = bool(rec.payment_term_id)

    @api.model
    def refresh(self, connection, client):
        rows = list(client.query('SELECT * FROM Term', 'Term'))
        new = self._upsert(connection, rows, lambda r: {
            'name': r.get('Name'), 'due_days': int(r.get('DueDays') or 0),
            'discount_percent': float(r.get('DiscountPercent') or 0.0), 'discount_days': int(r.get('DiscountDays') or 0)})
        new.auto_map()
        return len(rows)

    def auto_map(self):
        Term = self.env['account.payment.term']
        for rec in self.filtered(lambda m: not m.payment_term_id):
            term = Term.search([('name', '=ilike', rec.name)], limit=1)
            if not term:
                for candidate in Term.search([]):
                    lines = candidate.line_ids
                    if len(lines) == 1 and lines.nb_days == rec.due_days and lines.value == 'percent':
                        term = candidate
                        break
            if not term and rec.connection_id.import_create_terms and rec.active_in_qbo:
                term = Term.create({'name': rec.name, 'line_ids': [(0, 0, {'value': 'percent', 'value_amount': 100,
                                                                           'nb_days': rec.due_days})]})
            rec.payment_term_id = term

    @api.model
    def for_term(self, connection, term):
        if not term:
            return None
        entry = self.search([('connection_id', '=', connection.id), ('payment_term_id', '=', term.id),
                             ('active_in_qbo', '=', True)], limit=1)
        return entry.qbo_id if entry else None


class QboPayMethodMap(models.Model):
    _name = 'qbo.paymethod.map'
    _inherit = 'qbo.map.mixin'
    _description = 'QuickBooks Payment Method'

    method_type = fields.Char('Type', help='Credit card, or another kind of payment.')
    journal_id = fields.Many2one('account.journal', 'Odoo journal',
                                 domain="[('type', 'in', ('bank', 'cash', 'credit')), ('company_id', '=', company_id)]",
                                 help='Payments made with this method in QuickBooks land in this journal; payments '
                                      'from this journal carry this method.')

    @api.depends('journal_id')
    def _compute_mapped(self):
        for rec in self:
            rec.is_mapped = bool(rec.journal_id)

    @api.model
    def refresh(self, connection, client):
        rows = list(client.query('SELECT * FROM PaymentMethod', 'PaymentMethod'))
        self._upsert(connection, rows, lambda r: {'name': r.get('Name'), 'method_type': r.get('Type')})
        return len(rows)


class QboDimensionMap(models.Model):
    _name = 'qbo.dimension.map'
    _inherit = 'qbo.map.mixin'
    _description = 'QuickBooks Class or Location'

    kind = fields.Selection([('class', 'Class'), ('location', 'Location')], required=True, help='Class or location.')
    full_name = fields.Char(help='Name with parents, for example West:Retail.')
    analytic_account_id = fields.Many2one('account.analytic.account', 'Odoo analytic account',
                                          help='Odoo analytic account that stands for it.')

    @api.depends('analytic_account_id')
    def _compute_mapped(self):
        for rec in self:
            rec.is_mapped = bool(rec.analytic_account_id)

    @api.model
    def refresh(self, connection, client):
        count = 0
        for kind, entity, plan in (('class', 'Class', connection.class_plan_id),
                                   ('location', 'Department', connection.location_plan_id)):
            try:
                rows = list(client.query(f'SELECT * FROM {entity}', entity))
            except QboError as exc:
                if exc.kind in ('plan', 'rejected'):
                    continue
                raise
            count += len(rows)
            existing = self.with_context(active_test=False).search([('connection_id', '=', connection.id),
                                                                    ('kind', '=', kind)])
            by_id = {e.qbo_id: e for e in existing}
            for row in rows:
                vals = {'name': row.get('Name'), 'full_name': row.get('FullyQualifiedName'),
                        'active_in_qbo': row.get('Active', True) is not False, 'raw': json.dumps(row)[:20000]}
                entry = by_id.get(str(row['Id']))
                if entry:
                    entry.write(vals)
                else:
                    entry = self.create(dict(vals, connection_id=connection.id, qbo_id=str(row['Id']), kind=kind))
                if not entry.analytic_account_id and plan:
                    account = self.env['account.analytic.account'].search(
                        [('plan_id', '=', plan.id), ('name', '=ilike', entry.name)], limit=1)
                    if not account and connection.import_create_analytic:
                        account = self.env['account.analytic.account'].create(
                            {'name': entry.name, 'plan_id': plan.id, 'company_id': connection.company_id.id})
                    entry.analytic_account_id = account
        return count

    @api.model
    def for_distribution(self, connection, distribution, kind):
        """QuickBooks class or location from an analytic distribution (the largest share wins)."""
        plan = connection.class_plan_id if kind == 'class' else connection.location_plan_id
        default = (connection.default_class_id if kind == 'class' else connection.default_location_id).qbo_id
        if not plan or not distribution:
            return default or None
        best, share = None, -1.0
        for key, percent in distribution.items():
            for account_id in str(key).split(','):
                account = self.env['account.analytic.account'].browse(int(account_id)).exists()
                if account and account.plan_id.root_id == plan.root_id and percent > share:
                    entry = self.search([('connection_id', '=', connection.id), ('kind', '=', kind),
                                         ('analytic_account_id', '=', account.id), ('active_in_qbo', '=', True)],
                                        limit=1)
                    if entry:
                        best, share = entry.qbo_id, percent
        return best or default or None

    @api.model
    def distribution_for(self, connection, class_id=None, location_id=None):
        """Analytic distribution for a QuickBooks class and location."""
        out = {}
        for kind, qbo_id in (('class', class_id), ('location', location_id)):
            if not qbo_id:
                continue
            entry = self.search([('connection_id', '=', connection.id), ('kind', '=', kind),
                                 ('qbo_id', '=', str(qbo_id))], limit=1)
            if entry.analytic_account_id:
                out[str(entry.analytic_account_id.id)] = 100.0
        return out or False


class QboFieldMap(models.Model):
    """Extra fields copied between Odoo and QuickBooks, chosen by the user."""
    _name = 'qbo.field.map'
    _description = 'QuickBooks Field Mapping'
    _order = 'object, sequence, id'

    connection_id = fields.Many2one('qbo.connection', 'QuickBooks company', required=True, ondelete='cascade',
                                    help='The QuickBooks company this record belongs to.')
    sequence = fields.Integer(default=10, help='Rules run in this order.')
    active = fields.Boolean(default=True, help='Off: the rule is not used.')
    object = fields.Selection([('customer', 'Customer'), ('vendor', 'Vendor'), ('item', 'Product'),
                               ('invoice', 'Invoice'), ('bill', 'Bill')], required=True,
                              help='QuickBooks record the rule works on.')
    field_id = fields.Many2one('ir.model.fields', 'Odoo field', required=True, ondelete='cascade',
                               domain="[('model', '=', odoo_model), ('ttype', 'in', ('char', 'text', 'integer', "
                                      "'float', 'monetary', 'date', 'boolean', 'selection', 'many2one', 'html'))]",
                               help='Odoo field that receives or gives the value.')
    odoo_model = fields.Char(compute='_compute_odoo_model', help='Odoo model of the field.')
    qbo_path = fields.Char('QuickBooks field', required=True,
                           help='Field name as QuickBooks spells it, with dots for parts: Notes, WebAddr.URI, '
                                'PrimaryPhone.FreeFormNumber, PrivateNote. For custom fields write CustomField:1 '
                                '(the custom field number).')
    direction = fields.Selection([('to_qbo', 'Odoo to QuickBooks'), ('from_qbo', 'QuickBooks to Odoo'),
                                  ('both', 'Both ways')], default='to_qbo', required=True,
                                 help='From QuickBooks to Odoo, from Odoo to QuickBooks, or both.')
    only_when_empty = fields.Boolean('Only fill empty values',
                                     help='The Odoo field is filled only when empty, so changes made in Odoo are kept.')

    @api.depends('object')
    def _compute_odoo_model(self):
        models_by_object = {'customer': 'res.partner', 'vendor': 'res.partner', 'item': 'product.product',
                            'invoice': 'account.move', 'bill': 'account.move'}
        for rec in self:
            rec.odoo_model = models_by_object.get(rec.object)

    @api.model
    def apply_out(self, connection, obj, record, payload):
        for line in self.search([('connection_id', '=', connection.id), ('object', '=', obj),
                                 ('direction', 'in', ('to_qbo', 'both'))]):
            value = record[line.field_id.name] if line.field_id.name in record._fields else None
            if hasattr(value, '_name'):
                value = value.display_name if value else ''
            if value in (None, False):
                continue
            if line.qbo_path.startswith('CustomField:'):
                payload.setdefault('CustomField', []).append(
                    {'DefinitionId': line.qbo_path.split(':', 1)[1], 'Type': 'StringType', 'StringValue': str(value)[:100]})
                continue
            target = payload
            parts = line.qbo_path.split('.')
            for part in parts[:-1]:
                target = target.setdefault(part, {})
            if line.only_when_empty and target.get(parts[-1]):
                continue
            target[parts[-1]] = value if isinstance(value, (int, float, bool)) else str(value)

    @api.model
    def apply_in(self, connection, obj, data, vals, record=None):
        for line in self.search([('connection_id', '=', connection.id), ('object', '=', obj),
                                 ('direction', 'in', ('from_qbo', 'both'))]):
            if line.qbo_path.startswith('CustomField:'):
                number = line.qbo_path.split(':', 1)[1]
                value = next((c.get('StringValue') for c in data.get('CustomField') or []
                              if str(c.get('DefinitionId')) == number), None)
            else:
                value = data
                for part in line.qbo_path.split('.'):
                    value = value.get(part) if isinstance(value, dict) else None
            if value in (None, ''):
                continue
            name = line.field_id.name
            if line.only_when_empty and record is not None and record[name]:
                continue
            if line.field_id.ttype == 'many2one':
                target = self.env[line.field_id.relation].search([('display_name', '=ilike', value)], limit=1)
                if target:
                    vals[name] = target.id
            else:
                vals[name] = value


class QboReference(models.AbstractModel):
    """Reads the lists of a QuickBooks company used for mapping."""
    _name = 'qbo.reference'
    _description = 'QuickBooks lists'

    @api.model
    def refresh_all(self, connection):
        client = connection._client()
        counts = {}
        for model in ('qbo.account.map', 'qbo.tax.map', 'qbo.term.map', 'qbo.paymethod.map', 'qbo.dimension.map'):
            try:
                counts[model] = self.env[model].refresh(connection, client)
            except QboError as exc:
                if exc.kind in ('auth', 'timeout', 'network', 'server', 'rate_limit'):
                    raise
                _logger.info('QuickBooks %s: %s not read: %s', connection.id, model, exc)
        connection.last_reference_sync = fields.Datetime.now()
        return counts


def ref_or_none(value):
    return ref(value) if value else None


def require(value, message):
    if not value:
        raise UserError(message)
    return value
