from unittest.mock import patch

from odoo import fields
from odoo.tests.common import TransactionCase
from odoo.tools import mute_logger

from ..lib.client import exchange_code
from . import fake_qbo as F

QUIET = tuple(f'odoo.addons.prisma_quickbooks_connector.{name}' for name in (
    'models.qbo_job', 'models.qbo_connection', 'models.export', 'models.import_qbo', 'models.qbo_mapping',
    'models.reports', 'controllers.webhook', 'controllers.connect', 'lib.client'))


class QboCase(TransactionCase):
    """An Odoo company connected to a FakeQbo (a US company with automated sales tax unless COUNTRY says)."""

    COUNTRY = 'US'
    FAKE = {}

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env = cls.env(context=dict(cls.env.context, tracking_disable=True, qbo_no_pdf=True))
        cls.company = cls.env.company
        Param = cls.env['ir.config_parameter'].sudo()
        Param.set_str('prisma_qbo.client_id', F.CLIENT_ID)
        Param.set_str('prisma_qbo.client_secret', F.CLIENT_SECRET)
        Param.set_str('prisma_qbo.verifier_token', F.VERIFIER)
        Param.set_str('prisma_qbo.test_base_url', 'http://odoo.test')
        cls.usd = cls.env.ref('base.USD')
        cls.eur = cls.env.ref('base.EUR')
        cls.eur.active = True
        cls.bank = cls.env['account.journal'].search([('type', '=', 'bank'), ('company_id', '=', cls.company.id)],
                                                     limit=1)
        cls.sale_journal = cls.env['account.journal'].search([('type', '=', 'sale'),
                                                              ('company_id', '=', cls.company.id)], limit=1)
        cls.misc = cls.env['account.journal'].search([('type', '=', 'general'), ('company_id', '=', cls.company.id)],
                                                     limit=1)
        Account = cls.env['account.account']
        cls.income = Account.search([('company_ids', 'in', cls.company.id), ('account_type', '=', 'income')], limit=1)
        cls.expense = Account.search([('company_ids', 'in', cls.company.id), ('account_type', '=', 'expense')],
                                     limit=1)
        cls.receivable = cls.company.partner_id.property_account_receivable_id
        cls.payable = cls.company.partner_id.property_account_payable_id
        cls.tax_liability = Account.create({'name': 'Tax payable QB', 'code': 'QBT1', 'account_type': 'liability_current',
                                            'company_ids': [(6, 0, cls.company.ids)]})
        cls.cogs = Account.create({'name': 'COGS QB', 'code': 'QBC1', 'account_type': 'expense_direct_cost',
                                   'company_ids': [(6, 0, cls.company.ids)]})
        Tax = cls.env['account.tax']
        cls.sale_tax = Tax.create({'name': 'Sales 8%', 'amount': 8,
                                  'type_tax_use': 'sale', 'company_id': cls.company.id})
        cls.vat_sale = Tax.create({'name': 'VAT 20% S', 'amount': 20, 'type_tax_use': 'sale',
                                   'company_id': cls.company.id})
        cls.vat_purchase = Tax.create({'name': 'VAT 20% P', 'amount': 20, 'type_tax_use': 'purchase',
                                       'company_id': cls.company.id})
        Tax.search([('company_id', '=', cls.company.id), ('id', 'not in', (cls.sale_tax | cls.vat_sale |
                                                                           cls.vat_purchase).ids)]).active = False
        cls.partner = cls.env['res.partner'].create({'name': 'Acme Corp', 'email': 'ap@acme.example',
                                                     'is_company': True, 'customer_rank': 1, 'street': '200 Dock St',
                                                     'city': 'Newark', 'zip': '07105',
                                                     'country_id': cls.env.ref('base.us').id})
        cls.vendor = cls.env['res.partner'].create({'name': 'Pacific Steel', 'email': 'orders@pacsteel.example',
                                                    'is_company': True, 'supplier_rank': 1, 'vat': '12-3456789'})
        cls.product = cls.env['product.product'].create({'name': 'Pallet rack', 'default_code': 'RACK-8',
                                                         'list_price': 310.0, 'standard_price': 180.0, 'type': 'consu',
                                                         'property_account_income_id': cls.income.id,
                                                         'property_account_expense_id': cls.expense.id,
                                                         'taxes_id': [(6, 0, cls.sale_tax.ids)]})
        cls.service = cls.env['product.product'].create({'name': 'Installation', 'default_code': 'INSTALL',
                                                         'list_price': 85.0, 'type': 'service',
                                                         'property_account_income_id': cls.income.id,
                                                         'taxes_id': [(6, 0, [])]})
        cls.connection = cls.env['qbo.connection'].create({
            'name': 'Northwind', 'sync_from': '2026-01-01', 'sale_journal_id': cls.sale_journal.id,
            'misc_journal_id': cls.misc.id})

    def setUp(self):
        super().setUp()
        self.enterContext(mute_logger(*QUIET))
        self.fake = F.FakeQbo(country=self.COUNTRY, **self.FAKE)
        self.sleeps = []
        Connection = type(self.env['qbo.connection'])
        for name, value in (('_client_transport', lambda s: self.fake), ('_client_sleep', lambda s: self.sleeps.append)):
            p = patch.object(Connection, name, value)
            p.start()
            self.addCleanup(p.stop)
        self.connect()

    # ------------------------------------------------------------------ helpers
    def connect(self):
        answer = exchange_code('good-code', 'http://odoo.test/qbo/connect/callback', F.CLIENT_ID, F.CLIENT_SECRET,
                               transport=self.fake)
        self.connection.finish_connection(answer, F.REALM)
        self.map_accounts()

    def map_accounts(self):
        Map = self.env['qbo.account.map']
        pairs = {'1000': self.bank.default_account_id, '1200': self.receivable, '2000': self.payable,
                 '2100': self.tax_liability, '4000': self.income, '6000': self.expense, '5000': self.cogs}
        for number, account in pairs.items():
            entry = Map.by_qbo(self.connection, self.fake.account_id(number))
            entry.account_id = account

    def run_jobs(self, **context):
        jobs = self.env['qbo.job'].search([('state', '=', 'pending')])
        jobs.with_context(**context).run()
        return jobs

    def invoice(self, lines=None, partner=None, move_type='out_invoice', post=True, date='2026-11-02', **vals):
        lines = lines or [(self.product, 2, 310.0, self.sale_tax), (self.service, 4, 85.0, None)]
        move = self.env['account.move'].create(dict({
            'move_type': move_type, 'partner_id': (partner or self.partner).id, 'invoice_date': date,
            'invoice_line_ids': [(0, 0, {'product_id': p.id, 'quantity': q, 'price_unit': u,
                                         'tax_ids': [(6, 0, t.ids if t else [])]}) for p, q, u, t in lines]}, **vals))
        if post:
            move.action_post()
        return move

    def bill(self, amount=500.0, tax=None, post=True, ref='INV-5521', date='2026-11-03'):
        move = self.env['account.move'].create({
            'move_type': 'in_invoice', 'partner_id': self.vendor.id, 'invoice_date': date, 'ref': ref,
            'invoice_line_ids': [(0, 0, {'name': 'Steel uprights', 'quantity': 1, 'price_unit': amount,
                                         'account_id': self.expense.id,
                                         'tax_ids': [(6, 0, tax.ids if tax else [])]})]})
        if post:
            move.action_post()
        return move

    def pay(self, moves, amount=None, journal=None, date='2026-11-10'):
        wizard = self.env['account.payment.register'].with_context(
            active_model='account.move', active_ids=moves.ids).create({
                'payment_date': date, 'journal_id': (journal or self.bank).id,
                **({'amount': amount} if amount else {})})
        return wizard._create_payments()

    def binding(self, record, qbo_type=None):
        return self.env['qbo.binding'].lookup(self.connection, record, qbo_type)

    def qbo(self, entity, record):
        binding = self.binding(record, entity)
        return self.fake.get(entity, binding.qbo_id) if binding else None

    def today(self):
        return fields.Date.context_today(self.env.user)
