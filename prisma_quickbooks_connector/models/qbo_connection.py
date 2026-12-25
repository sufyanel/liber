import json
import secrets
import logging
import time
from datetime import date, datetime, timedelta

from markupsafe import Markup, escape

from odoo import _, api, fields, models, modules
from odoo.exceptions import UserError, ValidationError

from .qbo_extra import tracked
from ..lib.client import QboClient, QboError, refresh_tokens, revoke_token

_logger = logging.getLogger(__name__)

# access tokens kept in memory per database and connection: (token, expiry time)
TOKENS = {}

DIRECTIONS = [('off', 'Off'), ('to_qbo', 'Odoo to QuickBooks'), ('from_qbo', 'QuickBooks to Odoo'),
              ('both', 'Both ways')]
ONE_WAY_OUT = [('off', 'Off'), ('to_qbo', 'Odoo to QuickBooks')]
ONE_WAY_IN = [('off', 'Off'), ('from_qbo', 'QuickBooks to Odoo')]

MONTHS = {'January': 1, 'February': 2, 'March': 3, 'April': 4, 'May': 5, 'June': 6, 'July': 7, 'August': 8,
          'September': 9, 'October': 10, 'November': 11, 'December': 12}


class QboConnection(models.Model):
    """One QuickBooks Online company (realm) linked to one Odoo company, with all its sync choices."""
    _name = 'qbo.connection'
    _description = 'QuickBooks Company'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _order = 'sequence, id'

    # ------------------------------------------------------------------ identity
    name = fields.Char(required=True, default=lambda s: _('QuickBooks'), tracking=True,
                       help='Name of the connection in Odoo.')
    sequence = fields.Integer(default=10, help='Order in lists.')
    active = fields.Boolean(default=True, help='Off: archived, nothing is synced.')
    company_id = fields.Many2one('res.company', 'Odoo company', required=True, default=lambda s: s.env.company,
                                 index=True,
                                 help='Odoo company whose books are linked to this QuickBooks company.')
    environment = fields.Selection([('production', 'Live company'), ('sandbox', 'Sandbox (testing)')],
                                   default='production', required=True, tracking=True,
                                   help='Sandbox companies are made in the Intuit developer portal for testing. '
                                        'They use the development keys of the Intuit app.')
    state = fields.Selection([('draft', 'Not connected'), ('connected', 'Connected'),
                              ('expired', 'Connection expired'), ('disconnected', 'Disconnected')],
                             default='draft', required=True, readonly=True, tracking=True,
                             help='Not connected, connected, access expired, or disconnected.')
    realm_id = fields.Char('QuickBooks company ID', readonly=True, copy=False, index=True,
                           help='Intuit calls it the realm ID.')
    client_id = fields.Char('Own client ID', groups='base.group_system',
                            help='Leave empty to use the Intuit app keys from Settings. Fill it only when this '
                                 'company connects through another Intuit app.')
    client_secret = fields.Char('Own client secret', groups='base.group_system',
                                help='Client secret of an Intuit app used only by this company, instead of the one in '
                                     'Settings. Keep it private.')
    connected_at = fields.Datetime('Connected on', readonly=True, copy=False, help='When the company was connected.')
    connected_by = fields.Many2one('res.users', readonly=True, copy=False, help='User who connected the company.')
    token_status = fields.Char('Connection', compute='_compute_token_status',
                               help='Whether the access is good, and until when.')
    refresh_expires_at = fields.Datetime('Reconnect before', readonly=True, copy=False,
                                         help='Intuit ends the connection when it is not used for 100 days, and '
                                              'after five years at the latest.')

    # ------------------------------------------------------------------ what QuickBooks told us
    qbo_company_name = fields.Char('QuickBooks company', readonly=True, help='Name of the company in QuickBooks.')
    qbo_legal_name = fields.Char('Legal name', readonly=True, help='Legal name of the company in QuickBooks.')
    qbo_country = fields.Char('Country', readonly=True,
                              help='Country of the QuickBooks edition: it decides how taxes and tax IDs are sent.')
    qbo_email = fields.Char('Company email', readonly=True, help='Email of the QuickBooks company.')
    qbo_address = fields.Char('Address', readonly=True, help='Address of the QuickBooks company.')
    home_currency_id = fields.Many2one('res.currency', 'Home currency', readonly=True,
                                       help='Home currency of the QuickBooks company.')
    multicurrency = fields.Boolean('Multicurrency on', readonly=True,
                                   help='Multicurrency is on in QuickBooks; it cannot be switched off once on.')
    is_us = fields.Boolean('US company', readonly=True,
                           help='A US edition, which uses sales tax instead of VAT or GST codes.')
    automated_sales_tax = fields.Boolean('Automated sales tax', readonly=True,
                                         help='US companies where QuickBooks works out the sales tax from the '
                                              'address.')
    sales_tax_on = fields.Boolean('Sales tax on', readonly=True, help='Sales tax or VAT is switched on in QuickBooks.')
    class_tracking = fields.Selection([('none', 'Off'), ('txn', 'One class per document'),
                                       ('line', 'One class per line')], default='none', readonly=True,
                                      help='Classes in QuickBooks: off, one per document, or one per line.')
    location_tracking = fields.Boolean('Locations on', readonly=True, help='Locations are switched on in QuickBooks.')
    location_label = fields.Char('Location label', readonly=True, default='Location',
                                 help='What the company calls locations, for example Department or Store.')
    custom_numbers = fields.Boolean('Own document numbers allowed', readonly=True,
                                    help='QuickBooks lets other apps give document numbers.')
    inventory_on = fields.Boolean('Inventory tracking on', readonly=True,
                                  help='Quantity tracking is on in QuickBooks (Plus and Advanced).')
    books_closed_until = fields.Date('Books closed until', readonly=True,
                                     help='Documents dated on or before this day are refused by QuickBooks.')
    fiscal_start_month = fields.Integer('Fiscal year starts (month)', readonly=True, default=1,
                                        help='First month of the fiscal year in QuickBooks.')
    preferences_json = fields.Text(readonly=True, copy=False, help='Preferences of the QuickBooks company, as read.')
    last_reference_sync = fields.Datetime('Lists read', readonly=True, copy=False,
                                          help='When accounts, tax codes, terms and classes were last read.')
    cdc_cursor = fields.Datetime('Changes read up to', copy=False,
                                 help='The next check asks QuickBooks for changes made after this moment.')
    setup_done = fields.Boolean(copy=False, help='The setup steps were finished.')

    # ------------------------------------------------------------------ general sync choices
    sync_active = fields.Boolean('Sync on', default=True, tracking=True,
                                 help='Off: nothing is sent or read on its own. Buttons still work.')
    sync_from = fields.Date('Documents dated from', default=lambda s: fields.Date.context_today(s).replace(day=1),
                            help='Documents dated before this day are never sent on their own. Use Send '
                                 'existing documents for older ones.')
    use_webhooks = fields.Boolean('Use webhooks', default=True,
                                  help='QuickBooks tells Odoo about changes within a minute. The regular check '
                                       'still runs as a safety net.')
    conflict_policy = fields.Selection([
        ('odoo', 'Odoo wins'), ('qbo', 'QuickBooks wins'), ('newest', 'Latest change wins'),
        ('flag', 'Stop and ask'),
    ], 'When both sides changed', default='odoo', required=True,
        help='A record changed in Odoo and in QuickBooks since the last sync.')
    export_trigger = fields.Selection([('auto', 'As soon as it is posted'), ('manual', 'Only with the button')],
                                      'Send documents', default='auto', required=True,
                                      help='Documents go to QuickBooks as soon as they are posted, or only with the '
                                           'button.')

    # ------------------------------------------------------------------ directions
    dir_customers = fields.Selection(DIRECTIONS, 'Customers', default='both', required=True,
                                     help='Which way customers go: both, Odoo to QuickBooks, QuickBooks to Odoo, or '
                                          'off.')
    dir_vendors = fields.Selection(DIRECTIONS, 'Vendors', default='both', required=True, help='Which way vendors go.')
    dir_products = fields.Selection(DIRECTIONS, 'Products and services', default='to_qbo', required=True,
                                    help='Which way products and services go.')
    dir_invoices = fields.Selection(DIRECTIONS, 'Invoices and credit notes', default='to_qbo', required=True,
                                    help='Which way invoices and credit notes go.')
    dir_bills = fields.Selection(DIRECTIONS, 'Vendor bills and refunds', default='to_qbo', required=True,
                                 help='Which way vendor bills and refunds go.')
    dir_payments = fields.Selection(DIRECTIONS, 'Customer payments', default='both', required=True,
                                    help='Which way customer payments go.')
    dir_bill_payments = fields.Selection(DIRECTIONS, 'Vendor payments', default='both', required=True,
                                         help='Which way vendor payments go.')
    dir_entries = fields.Selection(DIRECTIONS, 'Journal entries', default='off', required=True,
                                   help='Which way journal entries go.')
    dir_sales_receipts = fields.Selection(ONE_WAY_IN, 'Sales receipts and refunds', default='off', required=True,
                                          help='Sales paid on the spot in QuickBooks, made into a paid invoice.')
    dir_expenses = fields.Selection(ONE_WAY_IN, 'Expenses, checks and deposits', default='off', required=True,
                                    help='Money spent or received in QuickBooks without a bill or invoice, made '
                                         'into journal entries.')
    dir_estimates = fields.Selection(ONE_WAY_OUT, 'Quotations as estimates', default='off', required=True,
                                     help='Send Odoo quotations as QuickBooks estimates.')
    dir_purchase_orders = fields.Selection(ONE_WAY_OUT, 'Purchase orders', default='off', required=True,
                                           help='Send Odoo purchase orders to QuickBooks.')
    dir_stock = fields.Selection(ONE_WAY_OUT, 'Stock quantities', default='off', required=True,
                                 help='Quantity changes in Odoo become inventory adjustments in QuickBooks (US '
                                      'Plus and Advanced).')
    dir_attachments = fields.Boolean('Attach the PDF', default=True,
                                     help='The invoice PDF, or the file attached to a vendor bill, is added to '
                                          'the QuickBooks document.')

    # ------------------------------------------------------------------ contacts
    partner_match = fields.Selection([('email', 'Email'), ('name', 'Name'), ('email_name', 'Email, then name'),
                                      ('vat', 'Tax ID, then email')], 'Find contacts by', default='email_name',
                                     required=True,
                                     help='How QuickBooks contacts are matched to Odoo contacts before a new one is '
                                          'made.')
    name_format = fields.Selection([('name', 'Name'), ('company_name', 'Company: contact'),
                                    ('name_ref', 'Name and reference')], 'Name in QuickBooks', default='name',
                                   required=True,
                                   help='QuickBooks needs a name used only once across customers, vendors and '
                                        'employees.')
    customer_suffix = fields.Char('Suffix when the name is taken (customer)', default=' (C)',
                                  help='Added to a customer name already used by a vendor or employee, as QuickBooks '
                                       'wants names unique.')
    vendor_suffix = fields.Char('Suffix when the name is taken (vendor)', default=' (V)',
                                help='Added to a vendor name already used by a customer or employee.')
    currency_customers = fields.Selection([('per_currency', 'One QuickBooks contact per currency'),
                                           ('home', 'Home currency only')], 'Foreign currency contacts',
                                          default='per_currency', required=True,
                                          help='A QuickBooks customer or vendor keeps one currency forever.')
    send_tax_id = fields.Selection([('none', 'Do not send'), ('notes', 'In the notes'), ('field', 'Tax ID field')],
                                   'Tax ID', default='field', required=True,
                                   help='Tax ID field: the vendor tax ID everywhere; for customers, the Tax Reg. No. '
                                        'of the UK, Canada, Australia and other editions, and the GSTIN with its '
                                        'registration type in India. US customers keep it in the notes.')
    feature_reports = fields.Boolean(compute='_compute_features', help='Reports and checks are switched on.')
    feature_technical = fields.Boolean(compute='_compute_features', help='Technical menus are switched on.')
    fr_location = fields.Selection([('auto', 'From the contact country'), ('off', 'Not sent')],
                                   'Transaction location (France)', default='auto', required=True,
                                   help='QuickBooks France asks where each sale or purchase takes place: in France, '
                                        'in the French overseas departments, elsewhere in the EU, or outside the EU.')
    import_create_partners = fields.Boolean('Create contacts that are missing', default=True,
                                            help='Contacts not found in Odoo are made. Off: their documents wait in '
                                                 'Needs attention.')
    partner_category_id = fields.Many2one('res.partner.category', 'Tag for contacts from QuickBooks',
                                          help='Tag put on contacts made from QuickBooks.')
    sub_customers = fields.Selection([('child', 'Child contact'), ('flat', 'Separate contact')],
                                     'Sub customers and projects', default='child', required=True,
                                     help='QuickBooks sub customers and projects become child contacts, or separate '
                                          'contacts.')

    # ------------------------------------------------------------------ products
    item_mode = fields.Selection([('product', 'One item per product'), ('category', 'One item per product category'),
                                  ('account', 'One item per income account'),
                                  ('single', 'One item for everything')], 'Items in QuickBooks', default='product',
                                 required=True,
                                 help='One item per product category or per income account keeps the QuickBooks item '
                                      'list short while every amount still lands on the right account; the product '
                                      'name stays in the line description.')
    item_name_format = fields.Selection([('name', 'Name'), ('code_name', '[Code] Name'), ('code', 'Code')],
                                        'Item name', default='code_name', required=True,
                                        help='Name QuickBooks items get: the product name, [code] name, or the code.')
    single_item_name = fields.Char('Item used for every line', default='Sales',
                                   help='Name of the item used on every line when products are not sent one by one.')
    storable_as = fields.Selection([('inventory', 'Inventory item (quantity tracked)'),
                                    ('noninventory', 'Non inventory item')], 'Stored products become',
                                   default='noninventory', required=True,
                                   help='Inventory items need QuickBooks Plus or Advanced. Stock is usually kept '
                                        'in Odoo, so non inventory is the safer choice.')
    product_match = fields.Selection([('sku', 'Internal reference (SKU)'), ('name', 'Name'),
                                      ('sku_name', 'SKU, then name'), ('barcode', 'Barcode, then SKU')],
                                     'Find products by', default='sku_name', required=True,
                                     help='How QuickBooks items are matched to Odoo products before a new one is made.')
    export_cost = fields.Boolean('Send the cost', default=True, help='Product cost is sent as the item purchase cost.')
    export_sale_price = fields.Boolean('Send the sales price', default=True,
                                       help='Sales price is sent as the item sales price.')
    import_create_products = fields.Boolean('Create products that are missing', default=True,
                                            help='Products not found in Odoo are made.')
    product_category_id = fields.Many2one('product.category', 'Category for products from QuickBooks',
                                          help='Category of products made from QuickBooks.')
    item_category_mode = fields.Selection([('none', 'Do not use'), ('category', 'Odoo product category')],
                                          'QuickBooks categories', default='none', required=True,
                                          help='Odoo product categories become QuickBooks categories, or are not used.')

    # ------------------------------------------------------------------ documents
    doc_number_mode = fields.Selection([('odoo', 'Odoo number'), ('prefix', 'Prefix and Odoo number'),
                                        ('qbo', 'Let QuickBooks number it')], 'Document number', default='odoo',
                                       required=True,
                                       help='Number in QuickBooks: the Odoo number, a prefix and the Odoo number, or '
                                            'QuickBooks\' own.')
    doc_number_prefix = fields.Char('Number prefix', help='Put before the Odoo number, at most 21 characters in all.')
    duplicate_number = fields.Selection([('suffix', 'Add a suffix'), ('note', 'Let QuickBooks number it and keep '
                                                                              'ours in the memo'),
                                         ('stop', 'Stop and ask')], 'Number already used', default='note',
                                        required=True,
                                        help='When QuickBooks already has the number: add a suffix, let QuickBooks '
                                             'number it, or stop.')
    tax_mode = fields.Selection([('auto', 'Choose from the company'), ('ast', 'US automated sales tax'),
                                 ('us_code', 'US tax code per document'), ('line', 'Tax code on every line')],
                                'Tax handling', default='auto', required=True,
                                help='Choose from the company, US automated sales tax, US tax code marks, or a tax '
                                     'code on every line (VAT and GST).')
    send_tax_amount = fields.Boolean('Keep the Odoo tax amount', default=True,
                                     help='QuickBooks takes the tax Odoo worked out instead of calculating its own.')
    us_bill_tax = fields.Selection([('line', 'Add as an expense line'), ('skip', 'Leave out')],
                                   'US tax on vendor bills', default='line', required=True,
                                   help='US bills: tax added as an expense line, or left out.')
    us_bill_tax_account_id = fields.Many2one('qbo.account.map', 'Account for US bill tax',
                                             domain="[('connection_id', '=', id)]",
                                             help='QuickBooks account of the tax line on US bills.')
    discount_mode = fields.Selection([('net', 'Net price on the line'), ('line', 'Discount line on the document')],
                                     'Discounts', default='net', required=True,
                                     help='Discounts sent as a net price on the line, or as a discount line.')
    discount_account_id = fields.Many2one('qbo.account.map', 'Discount account', domain="[('connection_id', '=', id)]",
                                          help='QuickBooks account of discount lines.')
    total_tolerance = fields.Float('Allowed difference in totals', default=0.01, digits=(12, 2),
                                   help='A larger gap between the Odoo and QuickBooks totals makes the document wait.')
    closed_books = fields.Selection([('stop', 'Stop and ask'), ('move', 'Date it on the first open day')],
                                    'Books closed for that date', default='stop', required=True,
                                    help='A document dated in closed books: stop and ask, or date it on the first open '
                                         'day.')
    cancel_policy = fields.Selection([('void', 'Void it in QuickBooks'), ('delete', 'Delete it in QuickBooks'),
                                      ('flag', 'Leave it and tell me')], 'Cancelled in Odoo', default='void',
                                     required=True,
                                     help='A document cancelled in Odoo: void it in QuickBooks, delete it, or only '
                                          'tell.')
    qbo_void_policy = fields.Selection([('flag', 'Tell me'), ('cancel', 'Cancel it in Odoo')],
                                       'Voided or deleted in QuickBooks', default='flag', required=True,
                                       help='A document voided or deleted in QuickBooks: only tell, or cancel it in '
                                            'Odoo.')
    sale_journal_ids = fields.Many2many('account.journal', 'qbo_connection_sale_journal_rel', 'connection_id',
                                        'journal_id', 'Sales journals sent',
                                        domain="[('type', '=', 'sale'), ('company_id', '=', company_id)]",
                                        help='Empty: every sales journal.')
    purchase_journal_ids = fields.Many2many('account.journal', 'qbo_connection_purchase_journal_rel',
                                            'connection_id', 'journal_id', 'Purchase journals sent',
                                            domain="[('type', '=', 'purchase'), ('company_id', '=', company_id)]",
                                            help='Empty: every purchase journal.')
    send_email = fields.Boolean('Email the invoice from QuickBooks',
                                help='QuickBooks emails the invoice with its own Pay now link.')
    fetch_pay_link = fields.Boolean('Keep the QuickBooks payment link', default=True,
                                    help='With QuickBooks Payments, the link to pay online is kept on the invoice.')
    online_card = fields.Boolean('Customers can pay by card online',
                                 help='Turns on card payment on the QuickBooks invoice. Needs QuickBooks Payments.')
    online_bank = fields.Boolean('Customers can pay by bank transfer online',
                                 help='Turns on bank transfer (ACH) payment on the QuickBooks invoice. Needs '
                                      'QuickBooks Payments.')
    lookup_existing = fields.Boolean('Look for the document in QuickBooks first', default=True,
                                     help='Before a document is created, QuickBooks is searched for one with the same '
                                          'number and contact. When it is there (sent earlier, or typed in by hand) it '
                                          'is linked and updated instead of made twice.')
    class_plan_id = fields.Many2one('account.analytic.plan', 'Analytic plan sent as class',
                                    help='Analytic plan whose accounts are sent as QuickBooks classes.')
    location_source = fields.Selection([('plan', 'Analytic plan'), ('warehouse', 'Warehouse of the sales order')],
                                       'Location comes from', default='plan', required=True,
                                       help='Warehouse: invoices and estimates take the QuickBooks location linked to '
                                            'the warehouse of their sales order (on the Locations by warehouse list).')
    location_plan_id = fields.Many2one('account.analytic.plan', 'Analytic plan sent as location',
                                       help='Analytic plan whose accounts are sent as QuickBooks locations.')
    warehouse_map_ids = fields.One2many('qbo.warehouse.map', 'connection_id', 'Locations by warehouse',
                                        help='Warehouses and the QuickBooks location of each.')
    default_class_id = fields.Many2one('qbo.dimension.map', 'Class when none is set',
                                       domain="[('connection_id', '=', id), ('kind', '=', 'class')]",
                                       help='Class sent when the document has none.')
    default_location_id = fields.Many2one('qbo.dimension.map', 'Location when none is set',
                                          domain="[('connection_id', '=', id), ('kind', '=', 'location')]",
                                          help='Location sent when the document has none.')

    # ------------------------------------------------------------------ payments
    payment_account_id = fields.Many2one('qbo.account.map', 'Deposit to when the journal is not mapped',
                                         domain="[('connection_id', '=', id)]",
                                         help='Usually Payments to deposit (Undeposited Funds), so the bank deposit '
                                         'is matched in QuickBooks.')
    bill_payment_type = fields.Selection([('Check', 'Check or bank transfer'), ('CreditCard', 'Credit card')],
                                         'Vendor payments are', default='Check', required=True,
                                         help='Vendor payments are sent as checks or bank transfers, or as credit card '
                                              'payments.')
    apply_credits = fields.Boolean('Send credit notes applied to invoices', default=True,
                                   help='Credit notes reconciled with invoices in Odoo are applied to them in '
                                        'QuickBooks.')
    payment_journal_id = fields.Many2one('account.journal', 'Journal for payments from QuickBooks',
                                         domain="[('type', 'in', ('bank', 'cash', 'credit')), "
                                                "('company_id', '=', company_id)]",
                                         help='Used when a payment made in QuickBooks goes to an account or payment '
                                              'method not linked to an Odoo journal. Empty: the first bank journal.')
    writeoff_max = fields.Float('Write off differences up to', digits=(12, 2), default=0.0,
                                help='When a payment from QuickBooks settles an invoice but is short by no more than '
                                     'this (rounding, a bank fee), the rest is written off so the Odoo invoice is paid '
                                     'as in QuickBooks. 0: never.')
    writeoff_account_id = fields.Many2one('account.account', 'Write-off account',
                                          domain="[('company_ids', 'in', company_id), ('active', '=', True)]",
                                          help='Account of small differences written off when a payment is read.')
    qbo_payment_policy = fields.Selection([('cancel', 'Cancel it in Odoo'), ('flag', 'Tell me')],
                                          'Payment voided in QuickBooks', default='cancel', required=True,
                                          help='A payment voided in QuickBooks: cancel it in Odoo, or only tell.')

    # ------------------------------------------------------------------ journal entries
    entry_journal_ids = fields.Many2many('account.journal', 'qbo_connection_entry_journal_rel', 'connection_id',
                                         'journal_id', 'Journals sent as journal entries',
                                         domain="[('company_id', '=', company_id), ('type', 'in', ('general', "
                                                "'bank', 'cash', 'credit'))]",
                                         help='Miscellaneous, stock valuation, payroll or point of sale journals.')
    entry_mode = fields.Selection([('entry', 'Each entry'), ('daily', 'One summary per day'),
                                   ('monthly', 'One summary per month')], 'Journal entries sent as',
                                  default='entry', required=True,
                                  help='Journal entries sent one by one, or as a daily or monthly summary per journal.')

    # ------------------------------------------------------------------ from QuickBooks
    import_state = fields.Selection([('draft', 'Draft'), ('posted', 'Posted')], 'Documents from QuickBooks are',
                                    default='posted', required=True,
                                    help='Documents read from QuickBooks are left as drafts, or posted.')
    sale_journal_id = fields.Many2one('account.journal', 'Journal for invoices from QuickBooks',
                                      domain="[('type', '=', 'sale'), ('company_id', '=', company_id)]",
                                      help='Journal of invoices read from QuickBooks.')
    purchase_journal_id = fields.Many2one('account.journal', 'Journal for bills from QuickBooks',
                                          domain="[('type', '=', 'purchase'), ('company_id', '=', company_id)]",
                                          help='Journal of bills read from QuickBooks.')
    misc_journal_id = fields.Many2one('account.journal', 'Journal for entries from QuickBooks',
                                      domain="[('type', '=', 'general'), ('company_id', '=', company_id)]",
                                      help='Journal of journal entries read from QuickBooks.')
    import_create_accounts = fields.Boolean('Create accounts that are missing', default=False,
                                            help='Accounts read from QuickBooks with no Odoo account are created '
                                                 'with the matching type.')
    import_create_taxes = fields.Boolean('Create taxes that are missing', default=False,
                                         help='Taxes not found in Odoo are made from QuickBooks tax rates.')
    import_create_terms = fields.Boolean('Create payment terms that are missing', default=True,
                                         help='Payment terms not found in Odoo are made.')
    import_create_analytic = fields.Boolean('Create analytic accounts for classes and locations', default=True,
                                            help='Analytic accounts are made for QuickBooks classes and locations.')
    import_from = fields.Date('Read documents dated from',
                              help='Documents changed in QuickBooks but dated before this day are left out.')

    # ------------------------------------------------------------------ stock
    inventory_asset_account_id = fields.Many2one('qbo.account.map', 'Inventory asset account',
                                                 domain="[('connection_id', '=', id)]",
                                                 help='QuickBooks needs an asset account on every inventory item. Used '
                                                      'when the product category has no stock valuation account.')
    stock_adjust_account_id = fields.Many2one('qbo.account.map', 'Inventory adjustment account',
                                              domain="[('connection_id', '=', id)]",
                                              help='QuickBooks account of quantity adjustments sent from Odoo.')
    stock_location_ids = fields.Many2many('stock.location', string='Stock counted from',
                                          domain="[('usage', '=', 'internal')]",
                                          help='Empty: every internal location of the company.')

    # ------------------------------------------------------------------ people
    responsible_user_id = fields.Many2one('res.users', 'Responsible', default=lambda s: s.env.user,
                                          help='Person who looks after this company; gets the to-dos and the summary.')
    notify_user_ids = fields.Many2many('res.users', 'qbo_connection_notify_rel', 'connection_id', 'user_id',
                                       'Also tell',
                                       help='People who also get the to-dos.')
    notify_on_attention = fields.Boolean('To-do when something needs attention', default=True,
                                         help='A to-do is made when a job of this company needs attention.')
    activity_type_id = fields.Many2one('mail.activity.type', 'Activity type', help='Kind of to-do made.')
    activity_deadline_days = fields.Integer('Days to act', default=1, help='Days given to deal with the to-do.')
    daily_summary = fields.Boolean('Daily summary by email',
                                   help='Yesterday\'s sync figures are emailed to the responsible each morning.')
    alert_mode = fields.Selection([('none', 'Never'), ('critical', 'Connection lost or sending paused'),
                                   ('all', 'Every new problem')], 'Email at once', default='critical', required=True,
                                  help='An email right away, on top of the to-do. Critical: the connection to '
                                       'QuickBooks stopped working, or automatic sending paused.')
    alert_emails = fields.Char('Also email', help='Addresses outside Odoo users, separated by commas.')
    pause_after = fields.Integer('Pause sending when this many need attention', default=0,
                                 help='Automatic sending stops while this many documents need attention, so one '
                                      'broken setting does not fill the queue; it starts again by itself once they are '
                                      'fixed or ignored. Buttons still work. 0: never pause.')
    totals_check_days = fields.Integer('Check totals of documents sent in the last (days)', default=14,
                                       help='Once a day each document sent in these days is compared with '
                                            'QuickBooks to the cent, so a change made there afterwards shows up. '
                                            'One read call per 100 documents. 0: off.')
    sending_paused = fields.Boolean('Sending paused', readonly=True, copy=False,
                                    help='Sending stopped after too many failures in a row; it starts again with the '
                                         'button.')
    log_api_calls = fields.Boolean('Keep the full calls',
                                   help='Keeps what was sent and answered for every call. Useful to find a problem; '
                                        'switch it off afterwards.')

    # ------------------------------------------------------------------ counters
    job_attention_count = fields.Integer('Needs attention', compute='_compute_counts', help='Jobs that need attention.')
    job_pending_count = fields.Integer('Waiting', compute='_compute_counts', help='Jobs waiting to run.')
    binding_count = fields.Integer('Linked records', compute='_compute_counts',
                                   help='Odoo records linked to QuickBooks.')
    unmapped_count = fields.Integer('Not mapped', compute='_compute_counts',
                                    help='QuickBooks accounts, tax codes and terms with no Odoo record chosen.')
    mismatch_count = fields.Integer('Balances differ', compute='_compute_counts',
                                    help='Documents whose open amount differs between Odoo and QuickBooks.')
    read_calls_month = fields.Integer('Read calls this month', compute='_compute_counts',
                                      help='Intuit counts read calls (CorePlus) per month. Writes are free.')

    health_html = fields.Html('Health', compute='_compute_health', sanitize=False,
                              help='What is fine and what needs a look in this connection.')

    _realm_unique = models.Constraint('unique(realm_id, environment, company_id)',
                                      'This QuickBooks company is already connected to this Odoo company.')

    # ------------------------------------------------------------------ computes
    def _compute_token_status(self):
        now = fields.Datetime.now()
        for rec in self:
            if rec.state != 'connected':
                rec.token_status = dict(self._fields['state'].selection).get(rec.state)
            elif rec.refresh_expires_at and rec.refresh_expires_at < now + timedelta(days=14):
                rec.token_status = _('Connected, reconnect before %s', fields.Date.to_string(rec.refresh_expires_at))
            else:
                rec.token_status = _('Connected')

    def _compute_counts(self):
        Job = self.env['qbo.job'].sudo()
        month_start = fields.Datetime.now().replace(day=1, hour=0, minute=0, second=0)
        for rec in self:
            if not rec.id:
                rec.update({'job_attention_count': 0, 'job_pending_count': 0, 'binding_count': 0,
                            'unmapped_count': 0, 'mismatch_count': 0, 'read_calls_month': 0})
                continue
            rec.job_attention_count = Job.search_count([('connection_id', '=', rec.id), ('state', '=', 'attention')])
            rec.job_pending_count = Job.search_count([('connection_id', '=', rec.id), ('state', '=', 'pending')])
            rec.binding_count = self.env['qbo.binding'].sudo().search_count([('connection_id', '=', rec.id)])
            rec.unmapped_count = sum(self.env[m].sudo().search_count([('connection_id', '=', rec.id),
                                                                      ('active_in_qbo', '=', True),
                                                                      ('is_mapped', '=', False)])
                                     for m in ('qbo.account.map', 'qbo.tax.map'))
            rec.mismatch_count = self.env['qbo.mismatch'].sudo().search_count([('connection_id', '=', rec.id),
                                                                              ('state', '=', 'open')])
            self.env.cr.execute('SELECT count(*) FROM qbo_api_log WHERE connection_id = %s AND is_read AND '
                                'status_code < 300 AND create_date >= %s', [rec.id, month_start])
            rec.read_calls_month = self.env.cr.fetchone()[0]

    def _health_rows(self):
        """(label, ok, detail) for the health page. Nothing here calls QuickBooks."""
        self.ensure_one()
        now = fields.Datetime.now()
        config = self.env['qbo.config']
        suffix = '_sandbox' if self.environment == 'sandbox' else ''
        accounts = self.env['qbo.account.map'].search_count([('connection_id', '=', self.id),
                                                             ('active_in_qbo', '=', True)])
        webhook_token = bool(config.get('verifier_token' + suffix))
        days_left = (self.refresh_expires_at - now).days if self.refresh_expires_at else None
        return [
            (_('Connection'), self.state == 'connected', dict(self._fields['state'].selection).get(self.state)),
            (_('Renewal'), days_left is None or days_left > 14,
             _('%s days left', days_left) if days_left is not None else _('not connected yet')),
            (_('Webhooks'), webhook_token or not self.use_webhooks,
             _('verifier token set') if webhook_token else _('no verifier token: the change check does the work')),
            (_('Accounts and taxes mapped'), not self.unmapped_count, _('%s not mapped', self.unmapped_count)),
            (_('Queue'), not self.job_attention_count, _('%s need attention', self.job_attention_count)),
            (_('Open balances'), not self.mismatch_count, _('%s differ', self.mismatch_count)),
            (_('Read calls this month'), self.read_calls_month < 400000,
             _('%s of the 500,000 Intuit allows on its free tier', f'{self.read_calls_month:,}')),
            (_('Accounts in QuickBooks'), accounts < 240,
             _('%s (Simple Start, Essentials and Plus stop at 250)', accounts)),
            (_('Books closed until'), True, fields.Date.to_string(self.books_closed_until) if self.books_closed_until
             else _('not closed')),
        ]

    def _compute_health(self):
        for rec in self:
            if not rec.id:
                rec.health_html = False
                continue
            rows = []
            for label, ok, detail in rec._health_rows():
                css = 'text-success' if ok else 'text-danger'
                mark = '&#10003;' if ok else '&#9888;'
                rows.append(f'<tr><td class="{css}" style="width:2em">{mark}</td><td>{escape(label)}</td>'
                            f'<td class="text-muted">{escape(detail or "")}</td></tr>')
            rec.health_html = Markup(f'<table class="table table-sm">{"".join(rows)}</table>')

    @api.constrains('total_tolerance', 'activity_deadline_days')
    def _check_numbers(self):
        for rec in self:
            if rec.total_tolerance < 0 or rec.activity_deadline_days < 0:
                raise ValidationError(_('The allowed difference and the days to act cannot be negative.'))

    # ------------------------------------------------------------------ client
    def _app_keys(self):
        self.ensure_one()
        me = self.sudo()
        config = self.env['qbo.config']
        if me.client_id and me.client_secret:
            return me.client_id.strip(), me.client_secret.strip()
        suffix = '_sandbox' if self.environment == 'sandbox' else ''
        client_id, secret = config.get('client_id' + suffix), config.get('client_secret' + suffix)
        if not (client_id and secret):
            raise UserError(_('Fill in the Intuit app keys first: Settings > QuickBooks > Intuit app (%s keys).',
                              _('development') if self.environment == 'sandbox' else _('production')))
        return client_id.strip(), secret.strip()

    def _client_transport(self):
        """Hook for tests: an object with request(method, url, headers, params, body, timeout)."""
        return None

    def _client_sleep(self):
        return time.sleep

    def _key(self):
        return (self.env.cr.dbname, self.id)

    def _client(self):
        self.ensure_one()
        if self.state not in ('connected',) or not self.realm_id:
            raise QboError(_('%s is not connected to QuickBooks.', self.display_name), 'auth')
        config = self.env['qbo.config']
        base = config.get('api_url_sandbox' if self.environment == 'sandbox' else 'api_url')
        return QboClient(self.realm_id, self._token_provider(), environment=self.environment, base_url=base or None,
                         minor_version=config.get('minor_version'), transport=self._client_transport(),
                         timeout=config.get('timeout'), retries=config.get('retries'), sleep=self._client_sleep(),
                         on_call=self._call_logger(), page_size=config.get('page_size'),
                         capture=bool(self.log_api_calls or config.get('log_api_calls')))

    def _token_provider(self):
        connection = self

        def provider(force=False):
            cached = TOKENS.get(connection._key())
            if cached and not force and cached[1] > time.time() + 120:
                return cached[0]
            return connection._refresh_access(force=force)
        return provider

    def _refresh_access(self, force=False):
        """Renew the access token. The refresh token rolls, so the new one is saved at once in its own
        transaction: a sync that fails later must not lose it."""
        self.ensure_one()
        in_test = bool(modules.module.current_test)
        cr = self.env.cr if in_test else self.env.registry.cursor()
        try:
            env = self.env(cr=cr, su=True)
            cr.execute('SELECT id FROM qbo_token WHERE connection_id = %s FOR UPDATE', [self.id])
            token = env['qbo.token'].search([('connection_id', '=', self.id)], limit=1)
            if not token or not token.refresh_token:
                raise QboError(_('There is no QuickBooks connection to renew. Press Connect.'), 'auth')
            now = time.time()
            # another worker may have renewed it a moment ago
            if not force and token.access_token and token.access_expires_at and \
                    token.access_expires_at.timestamp() > now + 120:
                TOKENS[self._key()] = (token.access_token, token.access_expires_at.timestamp())
                return token.access_token
            client_id, secret = self.sudo()._app_keys()
            config = self.env['qbo.config']
            try:
                answer = refresh_tokens(token.refresh_token, client_id, secret, transport=self._client_transport(),
                                        token_url=config.get('token_url'), timeout=config.get('timeout'))
            except QboError as exc:
                if exc.kind == 'auth':
                    lost = env[self._name].browse(self.id)
                    lost.write({'state': 'expired'})
                    lost._alert('critical', _('QuickBooks connection lost'),
                                _('QuickBooks refused to renew the access of %s. Nothing is sent or read until '
                                  'someone presses Connect again.', lost.display_name))
                    if not in_test:
                        cr.commit()
                raise
            token.store(answer)
            env[self._name].browse(self.id).write({
                'refresh_expires_at': token.refresh_expires_at,
                'state': 'connected',
            })
            if not in_test:
                cr.commit()
            TOKENS[self._key()] = (answer['access_token'], now + int(answer.get('expires_in') or 3600))
            return answer['access_token']
        finally:
            if not in_test:
                cr.close()

    def _call_logger(self):
        connection_id = self.id
        full = self.log_api_calls or self.env['qbo.config'].get('log_api_calls')
        Log = self.env['qbo.api.log'].sudo()
        buffer = self.env.context.get('qbo_log_buffer')

        def log(method, path, status, ms, error, read, sent=None, answer=None):
            line = {'connection_id': connection_id, 'method': method, 'path': path[:250], 'duration_ms': ms,
                    'status_code': status or 0, 'error': (error or '')[:1000] or False, 'is_read': bool(read),
                    'full': bool(full), 'request_body': sent or False, 'response_body': answer or False}
            if buffer is not None:
                buffer.lines.append(line)
            else:
                Log.create(line)
        return log

    def _forget_token(self):
        for rec in self:
            TOKENS.pop(rec._key(), None)

    # ------------------------------------------------------------------ connecting
    def action_connect(self):
        """Off to Intuit: the user signs in, picks the company and comes back connected."""
        self.ensure_one()
        self._app_keys()
        return {'type': 'ir.actions.act_url', 'url': f'/qbo/connect/start?connection={self.id}', 'target': 'self'}

    def finish_connection(self, answer, realm_id, user=None):
        """Store the tokens from Intuit, read the company and its lists, map what can be mapped."""
        self.ensure_one()
        realm_id = str(realm_id or '')
        if not realm_id:
            raise UserError(_('Intuit came back without the company. Try again.'))
        if self.realm_id and self.realm_id != realm_id and self.env['qbo.binding'].search_count(
                [('connection_id', '=', self.id)]):
            raise UserError(_('This Odoo record is linked to another QuickBooks company. Make a new QuickBooks '
                              'company in Odoo for this one, so the links of the first stay right.'))
        token = self.env['qbo.token'].sudo().search([('connection_id', '=', self.id)], limit=1) or \
            self.env['qbo.token'].sudo().create({'connection_id': self.id})
        token.store(answer)
        self.sudo().write({'realm_id': realm_id, 'state': 'connected', 'connected_at': fields.Datetime.now(),
                           'connected_by': (user or self.env.user).id, 'refresh_expires_at': token.refresh_expires_at})
        TOKENS[self._key()] = (answer['access_token'], time.time() + int(answer.get('expires_in') or 3600))
        self.message_post(body=_('Connected to QuickBooks company %s.', realm_id))
        self.read_company()
        self.env['qbo.reference'].refresh_all(self)
        if not self.cdc_cursor:
            self.cdc_cursor = fields.Datetime.now()
        return True

    def read_company(self):
        """Company details and preferences: they decide which features the connector uses."""
        for rec in self:
            client = rec._client()
            info = client.company_info()
            prefs = client.preferences()
            rec._apply_company(info, prefs)
        return True

    def _apply_company(self, info, prefs):
        self.ensure_one()
        from ..lib.countries import to_alpha2
        address = info.get('CompanyAddr') or {}
        country = to_alpha2(info.get('Country') or address.get('Country')) or ''
        currency_prefs = prefs.get('CurrencyPrefs') or {}
        tax_prefs = prefs.get('TaxPrefs') or {}
        acc_prefs = prefs.get('AccountingInfoPrefs') or {}
        sales_prefs = prefs.get('SalesFormsPrefs') or {}
        product_prefs = prefs.get('ProductAndServicesPrefs') or {}
        home = (currency_prefs.get('HomeCurrency') or {}).get('value')
        currency = self.env['res.currency'].with_context(active_test=False).search([('name', '=', home)], limit=1) \
            if home else self.env['res.currency']
        if acc_prefs.get('ClassTrackingPerTxnLine'):
            class_tracking = 'line'
        elif acc_prefs.get('ClassTrackingPerTxn'):
            class_tracking = 'txn'
        else:
            class_tracking = 'none'
        close = acc_prefs.get('BookCloseDate')
        start_month = MONTHS.get((acc_prefs.get('FirstMonthOfFiscalYear') or 'January'), 1)
        self.write({
            'qbo_company_name': info.get('CompanyName'),
            'qbo_legal_name': info.get('LegalName'),
            'qbo_country': country,
            'qbo_email': (info.get('Email') or {}).get('Address'),
            'qbo_address': ', '.join(p for p in [address.get('Line1'), address.get('City'),
                                                 address.get('CountrySubDivisionCode'), address.get('PostalCode')] if p),
            'home_currency_id': currency.id,
            'multicurrency': bool(currency_prefs.get('MultiCurrencyEnabled')),
            'is_us': country == 'US',
            'automated_sales_tax': bool(tax_prefs.get('PartnerTaxEnabled')),
            'sales_tax_on': bool(tax_prefs.get('UsingSalesTax')),
            'class_tracking': class_tracking,
            'location_tracking': bool(acc_prefs.get('TrackDepartments')),
            'location_label': acc_prefs.get('DepartmentTerminology') or 'Location',
            'custom_numbers': sales_prefs.get('CustomTxnNumbers', True) is not False,
            'inventory_on': bool(product_prefs.get('QuantityOnHand')),
            'books_closed_until': close[:10] if close else False,
            'fiscal_start_month': start_month,
            'preferences_json': json.dumps(prefs)[:200000],
        })
        if currency and not currency.active:
            currency.active = True

    def action_disconnect(self):
        """Revoke the access at Intuit and forget the tokens. Links and history stay."""
        for rec in self:
            token = self.env['qbo.token'].sudo().search([('connection_id', '=', rec.id)], limit=1)
            if token.refresh_token:
                try:
                    client_id, secret = rec._app_keys()
                    revoke_token(token.refresh_token, client_id, secret, transport=rec._client_transport(),
                                 revoke_url=self.env['qbo.config'].get('revoke_url'))
                except UserError:
                    pass
            token.unlink()
            rec._forget_token()
            rec.write({'state': 'disconnected'})
            rec.message_post(body=_('Disconnected from QuickBooks.'))
        return True

    def mark_disconnected_by_intuit(self):
        """The user disconnected the app inside QuickBooks."""
        for rec in self.sudo():
            self.env['qbo.token'].sudo().search([('connection_id', '=', rec.id)]).unlink()
            rec._forget_token()
            rec.write({'state': 'disconnected'})
            rec.message_post(body=_('The app was disconnected from inside QuickBooks.'))

    # ------------------------------------------------------------------ helpers used by the sync
    def _compute_features(self):
        Config = self.env['qbo.config']
        reports, technical = Config.feature('reports'), Config.feature('technical')
        for connection in self:
            connection.feature_reports = reports
            connection.feature_technical = technical

    def effective_tax_mode(self):
        self.ensure_one()
        if self.tax_mode != 'auto':
            return self.tax_mode
        if self.is_us:
            return 'ast' if self.automated_sales_tax else 'us_code'
        return 'line'

    def direction_out(self, key):
        return self[f'dir_{key}'] in ('to_qbo', 'both')

    def direction_in(self, key):
        return self[f'dir_{key}'] in ('from_qbo', 'both')

    def open_date(self, day):
        """The date to send, given closed books: None when the document must stop."""
        self.ensure_one()
        if not self.books_closed_until or not day or day > self.books_closed_until:
            return day
        if self.closed_books == 'move':
            return self.books_closed_until + timedelta(days=1)
        return None

    def qbo_currency(self, currency):
        """Currency code to send, or None for the home currency."""
        self.ensure_one()
        home = self.home_currency_id or self.company_id.currency_id
        if not currency or currency == home:
            return None
        if not self.multicurrency:
            raise QboError(_('%(cur)s documents need multicurrency switched on in QuickBooks (it cannot be '
                             'switched off again).', cur=currency.name), 'plan')
        return currency.name

    @api.model
    def connections_for(self, company):
        return self.search([('company_id', '=', company.id), ('state', '=', 'connected')])

    # ------------------------------------------------------------------ buttons
    def action_refresh_lists(self):
        for rec in self:
            rec.read_company()
            self.env['qbo.reference'].refresh_all(rec)
        return self._notify(_('Company details and lists read again from QuickBooks.'))

    def action_check_changes(self):
        for rec in self:
            self.env['qbo.cdc'].pull(rec)
        self.env['qbo.job'].search([('connection_id', 'in', self.ids), ('state', '=', 'pending')], limit=200).run()
        return self._notify(_('Changes read from QuickBooks.'))

    def action_check_balances(self):
        found = sum(self.env['qbo.mismatch'].check(rec) for rec in self)
        action = self.action_open_mismatches()
        action['help'] = _('%s documents differ.', found)
        return action

    def action_test(self):
        self.ensure_one()
        info = self._client().company_info()
        return self._notify(_('QuickBooks answered: %s', info.get('CompanyName') or self.realm_id))

    def _notify(self, message, kind='success'):
        return {'type': 'ir.actions.client', 'tag': 'display_notification',
                'params': {'message': message, 'type': kind, 'sticky': False,
                           'next': {'type': 'ir.actions.client', 'tag': 'soft_reload'}}}

    def action_open_jobs(self):
        return self._open('qbo.job', _('Queue'), [('connection_id', 'in', self.ids)],
                          context={'search_default_attention': 1})

    def action_open_bindings(self):
        return self._open('qbo.binding', _('Linked records'), [('connection_id', 'in', self.ids)])

    def action_open_mismatches(self):
        return self._open('qbo.mismatch', _('Balances that differ'), [('connection_id', 'in', self.ids)],
                          context={'search_default_open': 1})

    def action_open_logs(self):
        return self._open('qbo.api.log', _('Call log'), [('connection_id', 'in', self.ids)])

    def action_open_account_map(self):
        return self._open('qbo.account.map', _('Accounts'), [('connection_id', 'in', self.ids)],
                          context={'default_connection_id': self[:1].id})

    def action_open_tax_map(self):
        return self._open('qbo.tax.map', _('Taxes'), [('connection_id', 'in', self.ids)],
                          context={'default_connection_id': self[:1].id})

    def _open(self, model, name, domain, context=None):
        return {'type': 'ir.actions.act_window', 'res_model': model, 'name': name, 'domain': domain,
                'view_mode': 'list,form', 'context': context or {}, 'target': 'current'}

    def action_setup(self):
        self.ensure_one()
        wizard = self.env['qbo.setup.wizard'].create({'connection_id': self.id})
        return wizard._action()

    # ------------------------------------------------------------------ crons
    @api.model
    @tracked('keep_alive')
    def _cron_keep_alive(self):
        """Renew tokens of quiet connections so the 100 day limit is never reached."""
        for rec in self.search([('state', '=', 'connected')]):
            token = self.env['qbo.token'].sudo().search([('connection_id', '=', rec.id)], limit=1)
            if token.refresh_rotated_at and token.refresh_rotated_at > fields.Datetime.now() - timedelta(days=20):
                continue
            try:
                rec._refresh_access(force=True)
            except QboError as exc:
                _logger.warning('QuickBooks %s: token renewal failed: %s', rec.id, exc)
                rec._warn(_('QuickBooks connection must be renewed'),
                          _('Intuit refused to renew the access: %s. Press Connect on the QuickBooks company.', exc))

    @api.model
    @tracked('lists')
    def _cron_reference(self):
        for rec in self.search([('state', '=', 'connected')]):
            try:
                rec.read_company()
                self.env['qbo.reference'].refresh_all(rec)
            except QboError as exc:
                _logger.warning('QuickBooks %s: lists not read: %s', rec.id, exc)

    def _warn(self, summary, note):
        for rec in self.sudo():
            if not rec.notify_on_attention:
                continue
            activity_type = rec.activity_type_id or self.env.ref('mail.mail_activity_data_todo')
            deadline = fields.Date.context_today(rec) + timedelta(days=rec.activity_deadline_days or 0)
            for user in rec.responsible_user_id | rec.notify_user_ids:
                if rec.activity_ids.filtered(lambda a, u=user: a.summary == summary and a.user_id == u):
                    continue
                rec.activity_schedule(activity_type_id=activity_type.id, user_id=user.id, summary=summary,
                                      date_deadline=deadline, note=note)

    def _alert(self, level, subject, body):
        """Email right away, following Email at once. level: critical or problem."""
        for rec in self.sudo():
            if rec.alert_mode == 'none' or (level == 'problem' and rec.alert_mode != 'all'):
                continue
            emails = [u.email for u in rec.responsible_user_id | rec.notify_user_ids if u.email]
            emails += [e.strip() for e in (rec.alert_emails or '').split(',') if e.strip()]
            if not emails:
                continue
            sender = rec.company_id.email_formatted or self.env.user.email_formatted or False
            self.env['mail.mail'].sudo().create({
                'subject': subject, 'email_to': ', '.join(dict.fromkeys(emails)), 'email_from': sender,
                'body_html': Markup('<p>%s</p><p>%s</p>') % (body, _('QuickBooks company: %s', rec.display_name)),
                'auto_delete': True,
            })

    def _attention_documents(self):
        self.ensure_one()
        return self.env['qbo.job'].search_count([('connection_id', '=', self.id), ('state', '=', 'attention'),
                                                 ('kind', '!=', 'pull')])

    def _update_pause(self):
        """Pause automatic sending while too many documents need attention; start again by itself."""
        paused = self.browse()
        for rec in self.sudo():
            should = bool(rec.pause_after) and rec._attention_documents() >= rec.pause_after
            if should and not rec.sending_paused:
                rec.sending_paused = True
                text = _('Automatic sending to QuickBooks is paused. Waiting for a fix: %(count)s, the limit is '
                         '%(limit)s. Fix or ignore them in the Queue; sending starts again by itself.',
                         count=rec._attention_documents(), limit=rec.pause_after)
                rec.message_post(body=text)
                rec._warn(_('QuickBooks: sending paused'), text)
                rec._alert('critical', _('QuickBooks: sending paused'), text)
            elif not should and rec.sending_paused:
                rec.sending_paused = False
                rec.message_post(body=_('Automatic sending to QuickBooks started again.'))
            if rec.sending_paused:
                paused |= rec
        return paused


class QboToken(models.Model):
    """Secrets of a connection, kept apart so only administrators can read them."""
    _name = 'qbo.token'
    _description = 'QuickBooks Access'

    connection_id = fields.Many2one('qbo.connection', required=True, ondelete='cascade', index=True,
                                    help='The QuickBooks company this record belongs to.')
    access_token = fields.Text(help='Access token, renewed every hour. Kept apart so only administrators can read it.')
    access_expires_at = fields.Datetime(help='When the access token expires.')
    refresh_token = fields.Char(help='Token that renews the access token. Intuit changes it from time to time.')
    refresh_expires_at = fields.Datetime(help='When the refresh token expires if not used.')
    refresh_rotated_at = fields.Datetime(help='When Intuit last gave a new refresh token.')
    hard_expires_at = fields.Datetime(
        help='Date after which Intuit asks the company to connect again, whatever '
        'happens.')

    _connection_unique = models.Constraint('unique(connection_id)', 'One access per QuickBooks company.')

    def store(self, answer):
        self.ensure_one()
        now = datetime.now().replace(microsecond=0)
        vals = {'access_token': answer['access_token'],
                'access_expires_at': now + timedelta(seconds=int(answer.get('expires_in') or 3600))}
        if answer.get('refresh_token') and answer['refresh_token'] != self.refresh_token:
            vals['refresh_token'] = answer['refresh_token']
            vals['refresh_rotated_at'] = now
        if answer.get('x_refresh_token_expires_in'):
            vals['refresh_expires_at'] = now + timedelta(seconds=int(answer['x_refresh_token_expires_in']))
        if answer.get('x_refresh_token_hard_expires_in') or answer.get('refresh_token_hard_expires_in'):
            seconds = answer.get('x_refresh_token_hard_expires_in') or answer.get('refresh_token_hard_expires_in')
            vals['hard_expires_at'] = now + timedelta(seconds=int(seconds))
        self.write(vals)


def month_bounds(day):
    first = day.replace(day=1)
    following = (first + timedelta(days=32)).replace(day=1)
    return first, following - timedelta(days=1)


def to_date(value):
    if not value:
        return None
    if isinstance(value, date):
        return value
    return fields.Date.to_date(str(value)[:10])


class QboConnectRequest(models.Model):
    """One trip to Intuit in progress: the state sent along, so the callback lands on the right company."""
    _name = 'qbo.connect.request'
    _description = 'QuickBooks Connection Request'
    _order = 'id desc'

    token = fields.Char(required=True, index=True, copy=False,
                        default=lambda s: secrets.token_urlsafe(24),
                        help='One-time value that ties Intuit\'s answer to this request.')
    connection_id = fields.Many2one('qbo.connection', required=True, ondelete='cascade',
                                    help='The QuickBooks company this record belongs to.')
    user_id = fields.Many2one('res.users', required=True, default=lambda s: s.env.user,
                              help='User who asked for the connection.')
    expires_at = fields.Datetime(required=True, default=lambda s: fields.Datetime.now() + timedelta(hours=1),
                                 help='The request is refused after this time.')
    done = fields.Boolean(readonly=True, help='The connection was finished.')

    _token_unique = models.Constraint('unique(token)', 'Token already used.')

    @api.model
    def find_open(self, token):
        if not token:
            return self.browse()
        return self.sudo().search([('token', '=', token), ('expires_at', '>', fields.Datetime.now()),
                                   ('done', '=', False)], limit=1)

    @api.autovacuum
    def _gc_old(self):
        self.sudo().search([('expires_at', '<', fields.Datetime.now() - timedelta(days=1))]).unlink()
