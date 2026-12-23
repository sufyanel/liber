import logging
import secrets
import time
from datetime import timedelta
from urllib.parse import urlencode

from odoo import _, api, fields, models
from odoo.exceptions import UserError

from ..lib import queries as Q
from ..lib.client import DEFAULT_API_VERSION, ShopifyClient, ShopifyError, normalize_domain

_logger = logging.getLogger(__name__)

MANAGER = 'prisma_shopify_connector.group_shopify_manager'


class ShopifyStore(models.Model):
    _name = 'shopify.store'
    _description = 'Shopify Store'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _order = 'sequence, name'

    name = fields.Char(required=True, tracking=True)
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    company_id = fields.Many2one('res.company', required=True, default=lambda s: s.env.company)
    color = fields.Integer()

    # connection
    domain = fields.Char('Shop domain', required=True, tracking=True,
                         help='The myshopify.com address, for example my-shop.myshopify.com')
    auth_type = fields.Selection([
        ('oauth', 'Connected from Odoo through the Shopify app'),
        ('client_credentials', 'Client ID and secret of an app in your own Shopify organization'),
        ('token', 'Admin API access token (older custom app)'),
    ], 'Sign-in method', required=True, default='oauth', tracking=True)
    granted_scopes = fields.Char('Permissions granted', readonly=True, copy=False)
    connected_at = fields.Datetime('Connected on', readonly=True, copy=False)
    connected_by_id = fields.Many2one('res.users', 'Connected by', readonly=True, copy=False)
    access_token = fields.Char('Admin API access token', groups=MANAGER, copy=False)
    client_id = fields.Char('Client ID', groups=MANAGER, copy=False)
    client_secret = fields.Char('Client secret', groups=MANAGER, copy=False)
    webhook_secret = fields.Char(
        'Webhook signing secret', groups=MANAGER, copy=False,
        help='Leave empty to use the client secret. Fill it only for webhooks created by hand '
             'in the Shopify admin, which are signed with the secret shown there.')
    cc_token = fields.Char(groups=MANAGER, copy=False)
    cc_token_expires = fields.Float(groups=MANAGER, copy=False)
    api_version = fields.Char('API version', required=True,
                              default=lambda s: s.env['shopify.config'].get('default_api_version') or DEFAULT_API_VERSION)
    api_base_url = fields.Char(
        'Test API address',
        groups=MANAGER, copy=False,
        help='Only for testing against a local copy of the Shopify API. Leave empty.')
    webhook_token = fields.Char(copy=False, readonly=True, groups=MANAGER,
                                default=lambda s: secrets.token_urlsafe(24))
    webhook_url = fields.Char('Webhook address', compute='_compute_webhook_url')
    state = fields.Selection([('draft', 'Not connected'), ('connected', 'Connected'), ('error', 'Error'),
                              ('disconnected', 'Disconnected')],
                             default='draft', readonly=True, copy=False, tracking=True)
    shop_name = fields.Char('Shop name', readonly=True, copy=False)
    shop_currency = fields.Char('Shop currency', readonly=True, copy=False)
    shop_timezone = fields.Char('Shop time zone', readonly=True, copy=False)
    last_check_message = fields.Text('Last check', readonly=True, copy=False)

    # what runs on its own
    sync_active = fields.Boolean(
        'Sync with Shopify', copy=False, tracking=True,
        help='Off: nothing is read from or sent to Shopify on its own; the buttons still work. '
             'Connecting a store never switches this on.')
    webhooks_wanted = fields.Boolean(
        'Get changes from Shopify at once', default=True,
        help='Shopify tells Odoo about new orders, products and customers within seconds (webhooks). '
             'Needs a public https address for Odoo. Without it, the scheduled checks still bring everything.')
    auto_import_orders = fields.Boolean('Check orders on schedule', default=True)
    auto_import_products = fields.Boolean('Check products on schedule', default=True)

    # sales defaults
    warehouse_id = fields.Many2one('stock.warehouse', check_company=True,
                                   domain="[('company_id', '=', company_id)]",
                                   default=lambda s: s.env['stock.warehouse'].search(
                                       [('company_id', '=', s.env.company.id)], limit=1))
    pricelist_id = fields.Many2one('product.pricelist', check_company=True)
    team_id = fields.Many2one('crm.team', 'Sales team', check_company=True)
    user_id = fields.Many2one('res.users', 'Salesperson')
    fallback_partner_id = fields.Many2one(
        'res.partner', 'Fallback customer',
        help='Orders that arrive with no customer at all (for example from a retail partner) '
             'are put on this contact. The delivery address still comes from the order.')
    order_name_mode = fields.Selection([('odoo', 'Odoo numbering (S00042)'), ('shopify', 'Shopify order number')],
                                       'Order reference', default='odoo', required=True,
                                       help='The Shopify number is always kept on the order and as customer reference.')
    order_prefix = fields.Char(help='Added in front of the Shopify order number, for example SHOP- gives SHOP-1024')
    import_unfulfilled = fields.Boolean('Not shipped', default=True)
    import_partially_fulfilled = fields.Boolean('Partly shipped', default=True)
    import_fulfilled = fields.Boolean('Shipped', default=True)
    import_pos_orders = fields.Boolean('Point of sale orders', default=True,
                                       help='Orders made in the Shopify POS app.')
    payment_term_id = fields.Many2one('account.payment.term', 'Payment terms', check_company=True,
                                      help='A payment gateway can have its own terms; those win.')
    tax_mode = fields.Selection([
        ('shopify', 'Use the taxes Shopify charged'),
        ('odoo', 'Let Odoo compute taxes (product taxes and fiscal position)'),
    ], 'Taxes', default='shopify', required=True,
        help='With Odoo taxes, order totals are not compared with Shopify.')
    fiscal_position_id = fields.Many2one('account.fiscal.position', 'Fiscal position', check_company=True,
                                         help='Empty: Odoo picks one from the customer address.')
    analytic_account_id = fields.Many2one('account.analytic.account', 'Analytic account', check_company=True,
                                          help='Put on every order line, so sales of this store show in analytic reports.')
    note_mode = fields.Selection([('note', 'In the order notes'), ('chatter', 'As a message on the order'),
                                  ('none', 'Not kept')], 'Customer note', default='note', required=True)
    cancel_in_shopify = fields.Boolean('Cancel in Shopify when cancelled in Odoo',
                                       help='Needs the write_orders permission.')
    cancel_reason = fields.Selection([('CUSTOMER', 'Customer changed or cancelled'), ('INVENTORY', 'Out of stock'),
                                      ('FRAUD', 'Fraud'), ('DECLINED', 'Payment declined'), ('STAFF', 'Staff error'),
                                      ('OTHER', 'Other')], 'Reason sent', default='OTHER', required=True)
    cancel_restock = fields.Boolean('Put the items back in Shopify stock', default=True)
    cancel_refund = fields.Boolean('Refund the customer in Shopify')
    cancel_notify = fields.Boolean('Shopify emails the customer')
    customer_match = fields.Selection([('email', 'Email'), ('email_phone', 'Email, then phone'),
                                       ('none', 'Never, always create')],
                                      'Find existing contacts by', default='email', required=True)
    customer_company = fields.Boolean('Create the company from the address',
                                      help='A company contact is made for the company name in the address, '
                                           'with the customer under it.')
    default_carrier_id = fields.Many2one('delivery.carrier', 'Carrier when no mapping fits', check_company=True)
    export_fulfillment = fields.Boolean('Send shipments to Shopify', default=True,
                                        help='When a delivery is validated, Shopify gets the items, carrier and tracking.')
    export_status = fields.Selection([('DRAFT', 'Draft'), ('ACTIVE', 'Active')], 'Status of new products in Shopify',
                                     default='DRAFT', required=True)
    export_vendor = fields.Char('Vendor sent', help='Empty: the company name.')
    export_type_from_category = fields.Boolean('Product type from the Odoo category')
    track_inventory = fields.Selection([('shopify', 'When Shopify tracks it'), ('always', 'Always'),
                                        ('never', 'Never')], 'Track stock on new products',
                                       default='shopify', required=True)
    payout_line_mode = fields.Selection([('net', 'One line with the amount paid out'),
                                         ('gross', 'Sales and fees on separate lines')],
                                        'Bank statement lines', default='net', required=True)

    import_orders_from = fields.Datetime('Import orders placed after', default=lambda s: fields.Datetime.now() - timedelta(days=7))
    import_paid = fields.Boolean('Paid', default=True)
    import_partially_paid = fields.Boolean('Partially paid', default=True)
    import_authorized = fields.Boolean('Authorized', default=True)
    import_pending = fields.Boolean('Pending', default=False)
    create_customers = fields.Boolean('Create customers', default=True)
    import_test_orders = fields.Boolean('Import test orders', help='Take orders placed with Shopify test payments.')
    import_images = fields.Boolean('Import product images', default=True)
    create_products = fields.Boolean(
        'Create missing products', default=False,
        help='When an order line has a product Odoo does not know, import the product from '
             'Shopify first. When off, the order waits in Needs attention.')
    validate_fulfilled = fields.Boolean(
        'Validate deliveries of fulfilled orders', default=True,
        help='Orders already fulfilled in Shopify get their delivery validated in Odoo.')
    import_refunds = fields.Boolean('Create credit notes for refunds', default=True)
    notify_customer = fields.Boolean('Shopify emails the customer on shipment', default=True)
    metafield_keys = fields.Char(
        'Metafields to read',
        help='Metafields to read with products, comma separated namespace.key, for example '
             'custom.franchise_cost, custom.material')
    shipping_product_id = fields.Many2one('product.product', required=True,
                                          default=lambda s: s.env.ref('prisma_shopify_connector.product_shipping', False))
    discount_product_id = fields.Many2one('product.product', required=True,
                                          default=lambda s: s.env.ref('prisma_shopify_connector.product_discount', False))
    tip_product_id = fields.Many2one('product.product', required=True,
                                     default=lambda s: s.env.ref('prisma_shopify_connector.product_tip', False))
    gift_card_product_id = fields.Many2one('product.product', required=True,
                                           default=lambda s: s.env.ref('prisma_shopify_connector.product_gift_card', False))
    default_workflow_id = fields.Many2one('shopify.workflow', 'Default workflow', check_company=True)
    gateway_ids = fields.One2many('shopify.gateway', 'store_id')
    location_ids = fields.One2many('shopify.location', 'store_id')
    export_stock_auto = fields.Boolean('Send stock on schedule', default=True)
    stock_source = fields.Selection([('free', 'Free to use (on hand minus reserved)'), ('on_hand', 'On hand'),
                                     ('forecast', 'Forecasted')], 'Quantity sent', default='free', required=True)
    stock_buffer = fields.Float('Keep back per product', digits='Product Unit',
                                help='Units held back from Shopify on every product, so the last pieces are not oversold.')

    # who is told about problems
    responsible_user_id = fields.Many2one('res.users', 'Responsible', default=lambda s: s.env.user,
                                          help='Gets a to-do when orders or products need attention.')
    notify_on_attention = fields.Boolean('Create a to-do when something needs attention', default=True)

    # products
    product_match = fields.Selection([
        ('sku_barcode', 'SKU, then barcode'), ('sku', 'SKU only'), ('barcode', 'Barcode only'),
        ('none', 'Never match, always create'),
    ], 'Match existing Odoo products by', default='sku_barcode', required=True)
    upd_name = fields.Boolean('Product name', default=True)
    upd_price = fields.Boolean('Sales price', default=True)
    upd_cost = fields.Boolean('Cost', default=True)
    upd_weight = fields.Boolean('Weight', default=True)
    upd_sku = fields.Boolean('SKU', default=True)
    upd_barcode = fields.Boolean('Barcode', default=True)
    upd_type = fields.Boolean('Goods or service', default=True)
    upd_description = fields.Boolean('Description', default=False)
    import_tags = fields.Boolean('Shopify tags as product tags', default=True)
    category_from_type = fields.Boolean('Product category from Shopify product type')
    product_category_id = fields.Many2one('product.category', 'Parent category',
                                          help='Categories made from Shopify product types are created under this one.')
    archive_deleted = fields.Boolean('Archive products deleted or archived in Shopify', default=True)
    price_pricelist_id = fields.Many2one('product.pricelist', 'Price list for Shopify prices', check_company=True,
                                         help='Prices sent to Shopify come from this pricelist.')
    compare_pricelist_id = fields.Many2one('product.pricelist', 'Price list for compare-at prices', check_company=True,
                                           help='Sent as the crossed out price when it is higher than the price.')
    export_prices_auto = fields.Boolean('Send prices on schedule')

    # orders, extra
    sync_order_tags = fields.Boolean('Shopify tags as order tags', default=True)
    risk_hold = fields.Selection([('none', 'Never'), ('high', 'When Shopify recommends cancelling'),
                                  ('medium', 'When Shopify recommends cancelling or investigating')],
                                 'Hold risky orders', default='high', required=True,
                                 help='Held orders stay quotations and appear in Needs attention.')
    currency_mode = fields.Selection([('shop', 'Shop currency'), ('presentment', 'Currency the customer paid in')],
                                     'Order currency', default='shop', required=True)
    refund_returns = fields.Boolean('Create a return when a refund restocks items')
    validate_returns = fields.Boolean('Validate those returns at once')

    # customers
    import_customers_auto = fields.Boolean('Import customers on schedule')
    customer_tags = fields.Boolean('Shopify tags as contact tags', default=True)
    last_customer_sync = fields.Datetime('Customers checked', readonly=True, copy=False)

    # payouts
    import_payouts = fields.Boolean('Import Shopify Payments payouts')
    payout_journal_id = fields.Many2one('account.journal', 'Bank journal for payouts', check_company=True,
                                        domain="[('type', '=', 'bank'), ('company_id', '=', company_id)]",
                                        help='A statement line is created for every paid payout.')
    last_payout_sync = fields.Datetime('Payouts checked', readonly=True, copy=False)

    # webhooks health
    use_webhooks = fields.Boolean(readonly=True, copy=False)
    webhook_state = fields.Selection([('off', 'Not registered'), ('ok', 'Working'), ('missing', 'Some missing')],
                                     default='off', readonly=True, copy=False)
    webhook_checked_at = fields.Datetime('Webhooks checked', readonly=True, copy=False)
    missing_scopes = fields.Text(readonly=True, copy=False)

    # rules and mappings
    rule_ids = fields.One2many('shopify.order.rule', 'store_id', context={'active_test': False})
    shipping_map_ids = fields.One2many('shopify.shipping.map', 'store_id')
    tax_map_ids = fields.One2many('shopify.tax.map', 'store_id')
    field_map_ids = fields.One2many('shopify.field.map', 'store_id', context={'active_test': False})

    # figures for the dashboard
    revenue_today = fields.Monetary(compute='_compute_kpis', currency_field='kpi_currency_id')
    revenue_7d = fields.Monetary('Sales 7 days', compute='_compute_kpis', currency_field='kpi_currency_id')
    revenue_30d = fields.Monetary('Sales 30 days', compute='_compute_kpis', currency_field='kpi_currency_id')
    revenue_prev_30d = fields.Monetary(compute='_compute_kpis', currency_field='kpi_currency_id')
    revenue_change = fields.Float('Change on previous 30 days (%)', compute='_compute_kpis')
    orders_30d = fields.Integer('Orders 30 days', compute='_compute_kpis')
    aov_30d = fields.Monetary('Average order', compute='_compute_kpis', currency_field='kpi_currency_id')
    refunds_30d = fields.Monetary('Refunds 30 days', compute='_compute_kpis', currency_field='kpi_currency_id')
    top_product_30d = fields.Char('Best seller 30 days', compute='_compute_kpis')
    kpi_currency_id = fields.Many2one('res.currency', compute='_compute_kpis')

    # sync marks
    last_product_sync = fields.Datetime('Products checked', readonly=True, copy=False)
    last_order_sync = fields.Datetime('Orders checked', readonly=True, copy=False)
    last_stock_sync = fields.Datetime('Stock sent', readonly=True, copy=False)

    # counters for the dashboard
    job_pending_count = fields.Integer(compute='_compute_counts')
    job_attention_count = fields.Integer(compute='_compute_counts')
    orders_today_count = fields.Integer(compute='_compute_counts')
    order_count = fields.Integer(compute='_compute_counts')
    product_count = fields.Integer(compute='_compute_counts')

    _domain_company_unique = models.Constraint(
        'unique(domain, company_id)', 'This shop is already connected for this company.')

    # ------------------------------------------------------------------ computes
    def _compute_webhook_url(self):
        base = self.env['ir.config_parameter'].sudo().get_str('web.base.url')
        for store in self:
            token = store.sudo().webhook_token
            store.webhook_url = f'{base}/shopify/webhook/{token}' if token else False

    def _compute_counts(self):
        Job = self.env['shopify.job']
        today = fields.Datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
        for store in self:
            store.job_pending_count = Job.search_count([('store_id', '=', store.id), ('state', 'in', ('pending', 'running'))])
            store.job_attention_count = Job.search_count([('store_id', '=', store.id), ('state', '=', 'attention')])
            orders = self.env['sale.order'].search_count([('shopify_store_id', '=', store.id)])
            store.order_count = orders
            store.orders_today_count = self.env['sale.order'].search_count(
                [('shopify_store_id', '=', store.id), ('create_date', '>=', today)])
            store.product_count = self.env['shopify.product.binding'].search_count([('store_id', '=', store.id)])

    def _compute_kpis(self):
        now = fields.Datetime.now()
        today = now.replace(hour=0, minute=0, second=0, microsecond=0)
        SaleOrder = self.env['sale.order']
        for store in self:
            base = [('shopify_store_id', '=', store.id), ('state', '=', 'sale')]

            def total(since, until=None):
                domain = base + [('date_order', '>=', since)]
                if until:
                    domain.append(('date_order', '<', until))
                groups = SaleOrder._read_group(domain, [], ['amount_total:sum', '__count'])
                return groups[0] if groups else (0.0, 0)

            store.kpi_currency_id = store.company_id.currency_id
            store.revenue_today = total(today)[0]
            store.revenue_7d = total(now - timedelta(days=7))[0]
            amount, count = total(now - timedelta(days=30))
            prev = total(now - timedelta(days=60), now - timedelta(days=30))[0]
            store.revenue_30d = amount
            store.revenue_prev_30d = prev
            store.revenue_change = ((amount - prev) / prev * 100.0) if prev else 0.0
            store.orders_30d = count
            store.aov_30d = amount / count if count else 0.0
            refunds = self.env['account.move']._read_group(
                [('shopify_refund_id', '!=', False), ('move_type', '=', 'out_refund'), ('state', '=', 'posted'),
                 ('invoice_date', '>=', (now - timedelta(days=30)).date()),
                 ('line_ids.sale_line_ids.order_id.shopify_store_id', '=', store.id)],
                [], ['amount_total:sum'])
            store.refunds_30d = refunds[0][0] if refunds else 0.0
            lines = self.env['sale.order.line']._read_group(
                [('order_id.shopify_store_id', '=', store.id), ('order_id.state', '=', 'sale'),
                          ('order_id.date_order', '>=', now - timedelta(days=30)), ('shopify_line_id', '!=', False)],
                ['product_id'], ['product_uom_qty:sum'], order='product_uom_qty:sum desc', limit=1)
            store.top_product_30d = lines[0][0].display_name if lines else False

    @api.onchange('domain')
    def _onchange_domain(self):
        for store in self:
            if store.domain:
                store.domain = normalize_domain(store.domain)
                if not store.name:
                    store.name = store.domain.split('.')[0].replace('-', ' ').title()

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('domain'):
                vals['domain'] = normalize_domain(vals['domain'])
        stores = super().create(vals_list)
        for store in stores:
            if not store.default_workflow_id:
                store.default_workflow_id = self.env['shopify.workflow'].create({
                    'name': _('%s default', store.name),
                    'company_id': store.company_id.id,
                })
        return stores

    def write(self, vals):
        if vals.get('domain'):
            vals['domain'] = normalize_domain(vals['domain'])
        if any(k in vals for k in ('client_id', 'client_secret', 'auth_type', 'domain')) \
                and 'cc_token' not in vals:
            vals.update(cc_token=False, cc_token_expires=0)
        before = {s.id: (s.sync_active, s.webhooks_wanted) for s in self}
        res = super().write(vals)
        if ('sync_active' in vals or 'webhooks_wanted' in vals) and not self.env.context.get('shopify_no_webhook_sync'):
            for store in self:
                if before.get(store.id) != (store.sync_active, store.webhooks_wanted):
                    store._sync_webhooks()
        return res

    def _sync_webhooks(self):
        """Register or remove webhooks to match the sync switches. Never blocks saving the settings."""
        self.ensure_one()
        if self.state != 'connected':
            return
        want = self.sync_active and self.webhooks_wanted
        if want == bool(self.use_webhooks):
            return
        uri = self._webhook_uri() or ''
        if want and not uri.startswith('https://'):
            self.message_post(body=_('Webhooks not registered: Odoo has no public https address (system parameter '
                                     'web.base.url). The scheduled checks bring the changes instead.'))
            return
        try:
            if want:
                self.action_register_webhooks()
            else:
                self.action_remove_webhooks()
        except (ShopifyError, UserError) as exc:
            self.message_post(body=_('Webhooks could not be changed: %s', exc))

    # ------------------------------------------------------------------ client
    def _client(self):
        """Return a ShopifyClient for this store. Tests patch _client_transport."""
        self.ensure_one()
        store = self.sudo()
        Token = self.env['shopify.store.token']
        client_id, client_secret = store.client_id, store.client_secret
        if store.auth_type == 'oauth':
            app = self.env['shopify.config'].app_credentials()
            client_id, client_secret = app

            def getter():
                return Token.read_for(store)

            def setter(token, expires, refresh=None, refresh_expires=0):
                Token.save_for(store, token, expires, refresh, refresh_expires)
        else:
            def getter():
                return store.cc_token, store.cc_token_expires

            def setter(token, expires, *_args):
                # Stored in the current transaction. If the job rolls back the token is simply
                # fetched again next time, which costs one extra request.
                store.with_context(tracking_disable=True).write({'cc_token': token, 'cc_token_expires': expires})

        return ShopifyClient(
            store.domain,
            auth_type=store.auth_type,
            access_token=store.access_token,
            client_id=client_id,
            client_secret=client_secret,
            api_version=store.api_version,
            token_getter=getter,
            token_setter=setter,
            transport=self._client_transport(),
            sleep=self._client_sleep(),
            base_url=store.api_base_url or None,
            on_call=self._call_logger() if self.env['shopify.config'].get('log_api_calls') else None,
        )

    def _call_logger(self):
        store_id = self.id
        Log = self.env['shopify.api.log'].sudo()
        buffer = self.env.context.get('shopify_log_buffer')

        def log(operation, ms, available, error):
            vals = {'store_id': store_id, 'operation': operation, 'duration_ms': ms,
                    'budget_left': available or 0, 'error': error or False}
            if buffer is not None:
                # a queue job keeps its log lines aside, so they survive when the job is rolled back
                buffer.lines.append(vals)
            else:
                Log.create(vals)
        return log

    def _client_transport(self):
        """Hook for tests: return an object with post(url, headers, body, timeout)."""
        return None

    def _client_sleep(self):
        return time.sleep

    def _metafield_keys(self):
        self.ensure_one()
        keys = [k.strip() for k in (self.metafield_keys or '').split(',') if k.strip()]
        return keys or None

    def _worker(self):
        """This store with full rights in its own company, for sync work started by a user."""
        self.ensure_one()
        if not self.active:
            raise UserError(_('The store %s is archived.', self.name))
        return self.sudo().with_company(self.company_id)

    # ------------------------------------------------------------------ buttons
    def action_connect(self):
        """Send the browser to Shopify to approve the app; Shopify sends it back connected."""
        self.ensure_one()
        return {'type': 'ir.actions.act_url', 'target': 'self',
                'url': '/shopify/oauth/start?' + urlencode({'shop': self.domain, 'company': self.company_id.id})}

    def action_disconnect(self):
        """Stop everything and remove the app from the shop. Orders and products stay in Odoo."""
        for store in self:
            store = store._worker()
            notes = []
            if store.state == 'connected':
                try:
                    client = store._client()
                    if store.auth_type == 'oauth':
                        # removes the app with its webhooks from the shop
                        client.mutate(Q.APP_UNINSTALL, {}, 'appUninstall')
                        notes.append(_('the app was removed from the shop'))
                    elif store.use_webhooks:
                        store.with_context(shopify_no_webhook_sync=True).action_remove_webhooks()
                        notes.append(_('webhooks removed'))
                except (ShopifyError, UserError) as exc:
                    notes.append(_('Shopify could not be told (%s); remove the app in the Shopify admin', exc))
            store._mark_disconnected()
            store.message_post(body=_('Disconnected from Shopify') + (': ' + ', '.join(notes) if notes else '.'))
            store.env['shopify.job'].search([('store_id', '=', store.id), ('state', '=', 'pending')]).write(
                {'state': 'cancel'})
        return self._notify(_('Disconnected. Orders, products and contacts already in Odoo are kept.'))

    def _mark_disconnected(self):
        self.env['shopify.store.token'].forget(self)
        self.with_context(shopify_no_webhook_sync=True).write({
            'state': 'disconnected', 'sync_active': False, 'use_webhooks': False, 'webhook_state': 'off',
            'access_token': False, 'cc_token': False, 'cc_token_expires': 0, 'granted_scopes': False,
            'last_check_message': _('Disconnected on %s', fields.Datetime.now()),
        })

    def action_open_settings(self):
        self.ensure_one()
        action = self.env['ir.actions.act_window']._for_xml_id('prisma_shopify_connector.action_shopify_settings')
        action['context'] = dict(action.get('context') or {}, default_shopify_store_id=self.id)
        return action

    def action_test_connection(self):
        self.ensure_one()
        self = self._worker()
        try:
            data = self._client().execute(Q.SHOP)
        except ShopifyError as exc:
            self.write({'state': 'error', 'last_check_message': str(exc)})
            raise UserError(_('Could not connect to %(store)s: %(err)s', store=self.domain, err=exc)) from exc
        shop = data.get('shop') or {}
        self.write({
            'state': 'connected',
            'shop_name': shop.get('name'),
            'shop_currency': shop.get('currencyCode'),
            'shop_timezone': shop.get('ianaTimezone'),
            'last_check_message': _('Connected to %s', shop.get('name') or self.domain),
        })
        self.action_import_locations()
        missing = self._check_scopes()
        warning = ''
        if missing:
            warning += _(' Missing app scopes: %s.', missing)
        company_currency = self.company_id.currency_id.name
        if shop.get('currencyCode') and shop.get('currencyCode') != company_currency:
            warning = _(' The shop currency %(shop)s differs from the company currency %(co)s; '
                        'orders are created in the shop currency.', shop=shop.get('currencyCode'), co=company_currency)
        return self._notify(_('Connected to %s.', shop.get('name') or self.domain) + warning)

    def _check_scopes(self):
        """Compare the scopes granted to the app with the ones the connector needs."""
        try:
            data = self._client().execute(Q.ACCESS_SCOPES)
        except ShopifyError as exc:
            _logger.info('Shopify %s: scopes not readable: %s', self.domain, exc)
            return False
        granted = {s['handle'] for s in ((data.get('currentAppInstallation') or {}).get('accessScopes') or [])}
        self.granted_scopes = ', '.join(sorted(granted)) or False
        # a write scope includes the matching read scope
        granted |= {g.replace('write_', 'read_', 1) for g in granted if g.startswith('write_')}
        missing = [f'{scope} ({why})' for scope, why in Q.REQUIRED_SCOPES.items() if scope not in granted]
        optional = [f'{scope} ({why})' for scope, why in Q.OPTIONAL_SCOPES.items() if scope not in granted]
        text = ''
        if missing:
            text += _('Required: %s', ', '.join(missing))
        if optional:
            text += ('\n' if text else '') + _('Optional, for extra features: %s', ', '.join(optional))
        self.missing_scopes = text or False
        return ', '.join(m.split(' ')[0] for m in missing)

    def action_import_locations(self):
        self.ensure_one()
        self = self._worker()
        Location = self.env['shopify.location']
        seen = Location
        for node in self._client().paginate(Q.LOCATIONS, {}, ['locations']):
            loc = Location.search([('store_id', '=', self.id), ('shopify_id', '=', node['id'])], limit=1)
            vals = {'name': node['name'], 'shopify_active': node.get('isActive', True),
                    'fulfills_online': node.get('fulfillsOnlineOrders', False)}
            if loc:
                loc.write(vals)
            else:
                vals.update(store_id=self.id, shopify_id=node['id'],
                            warehouse_id=self.warehouse_id.id if not seen else False)
                loc = Location.create(vals)
            seen |= loc
        return True

    def action_import_products(self):
        count = 0
        for store in self:
            store = store._worker()
            count += store.env['shopify.product.import'].queue_products(store)
        self.env['shopify.job']._trigger_worker()
        return self._notify(_('%s products queued for import.', count))

    def action_import_orders(self):
        count = 0
        for store in self:
            store = store._worker()
            count += store.env['shopify.order.import'].queue_orders(store)
        self.env['shopify.job']._trigger_worker()
        return self._notify(_('%s orders queued for import.', count))

    def action_export_stock(self):
        sent = 0
        for store in self:
            store = store._worker()
            sent += store.env['shopify.stock.export'].export_store(store)
        return self._notify(_('%s stock levels sent to Shopify.', sent))

    def action_check_stock(self):
        self.ensure_one()
        store = self._worker()
        store.env['shopify.stock.export'].refresh_comparison(store)
        action = self.env['ir.actions.act_window']._for_xml_id('prisma_shopify_connector.action_shopify_stock_level')
        action['domain'] = [('store_id', '=', self.id)]
        action['context'] = {'search_default_differences': 1}
        return action

    def action_process_jobs(self):
        self.env['shopify.job'].search([('store_id', 'in', self.ids), ('state', '=', 'pending')]).run()
        return self._notify(_('Queue processed.'))

    def _webhook_uri(self):
        self.ensure_one()
        return self.webhook_url

    def _webhook_topics(self):
        return list(Q.WEBHOOK_TOPICS) + list(Q.APP_TOPICS)

    def action_register_webhooks(self):
        self.ensure_one()
        self = self._worker()
        client = self._client()
        uri = self._webhook_uri()
        if not uri or not uri.startswith('https://'):
            raise UserError(_('Shopify only sends webhooks to an https address. Set the web.base.url '
                              'system parameter to the public https address of this Odoo.'))
        existing = {(n['topic'], n.get('uri')) for n in client.paginate(Q.WEBHOOKS, {}, ['webhookSubscriptions'])}
        created = 0
        for topic in self._webhook_topics():
            if (topic, uri) in existing:
                continue
            client.mutate(Q.WEBHOOK_CREATE, {'topic': topic, 'sub': {'uri': uri, 'format': 'JSON'}},
                          'webhookSubscriptionCreate')
            created += 1
        self.write({'use_webhooks': True, 'webhook_state': 'ok', 'webhook_checked_at': fields.Datetime.now()})
        return self._notify(_('%s webhooks registered.', created))

    def action_remove_webhooks(self):
        self.ensure_one()
        self = self._worker()
        client = self._client()
        uri = self._webhook_uri()
        removed = 0
        for node in list(client.paginate(Q.WEBHOOKS, {}, ['webhookSubscriptions'])):
            if node.get('uri') == uri:
                client.mutate(Q.WEBHOOK_DELETE, {'id': node['id']}, 'webhookSubscriptionDelete')
                removed += 1
        self.write({'use_webhooks': False, 'webhook_state': 'off'})
        return self._notify(_('%s webhooks removed.', removed))

    def action_check_webhooks(self):
        """Put back webhooks that disappeared (Shopify drops them after repeated delivery failures)."""
        restored = 0
        for store in self:
            store = store._worker()
            if not store.use_webhooks:
                continue
            client = store._client()
            uri = store._webhook_uri()
            existing = {n['topic'] for n in client.paginate(Q.WEBHOOKS, {}, ['webhookSubscriptions']) if n.get('uri') == uri}
            missing = [t for t in store._webhook_topics() if t not in existing]
            for topic in missing:
                client.mutate(Q.WEBHOOK_CREATE, {'topic': topic, 'sub': {'uri': uri, 'format': 'JSON'}},
                              'webhookSubscriptionCreate')
                restored += 1
            store.write({'webhook_state': 'ok', 'webhook_checked_at': fields.Datetime.now()})
            if missing:
                store.message_post(body=_('Webhooks put back: %s', ', '.join(missing)))
        return self._notify(_('%s webhooks put back.', restored))

    def action_import_customers(self):
        count = 0
        for store in self:
            store = store._worker()
            count += store.env['shopify.customer.sync'].queue_customers(store)
        self.env['shopify.job']._trigger_worker()
        return self._notify(_('%s customers queued for import.', count))

    def action_export_prices(self):
        sent = 0
        for store in self:
            store = store._worker()
            sent += store.env['shopify.product.export'].export_prices(store)
        return self._notify(_('%s prices sent to Shopify.', sent))

    def action_import_stock(self):
        self.ensure_one()
        store = self._worker()
        count = store.env['shopify.stock.export'].import_from_shopify(store)
        return self._notify(_('Stock of %s products set from Shopify.', count))

    def action_import_payouts(self):
        count = 0
        for store in self:
            store = store._worker()
            count += store.env['shopify.payout.import'].queue_payouts(store)
        self.env['shopify.job']._trigger_worker()
        return self._notify(_('%s payouts queued for import.', count))

    def action_open_connect(self):
        return self.env['shopify.connect.wizard'].open_wizard()

    def action_open_import_wizard(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_window', 'res_model': 'shopify.import.wizard', 'view_mode': 'form',
                'name': _('Import from Shopify'), 'target': 'new', 'context': {'default_store_id': self.id}}

    def action_open_sales_report(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_window', 'res_model': 'shopify.report.wizard', 'view_mode': 'form',
                'name': _('Shopify sales summary'), 'target': 'new',
                'context': {'default_store_ids': [(6, 0, self.ids)]}}

    def action_open_payouts(self):
        self.ensure_one()
        action = self.env['ir.actions.act_window']._for_xml_id('prisma_shopify_connector.action_shopify_payout')
        action['domain'] = [('store_id', '=', self.id)]
        return action

    def action_rotate_webhook_token(self):
        for store in self:
            store.sudo().webhook_token = secrets.token_urlsafe(24)
        return True

    def action_open_jobs(self):
        self.ensure_one()
        action = self.env['ir.actions.act_window']._for_xml_id('prisma_shopify_connector.action_shopify_job')
        action['domain'] = [('store_id', '=', self.id)]
        state = self.env.context.get('job_state')
        if state:
            action['context'] = {f'search_default_{state}': 1}
        return action

    def action_open_orders(self):
        self.ensure_one()
        action = self.env['ir.actions.act_window']._for_xml_id('sale.action_orders')
        action['domain'] = [('shopify_store_id', '=', self.id)]
        action['context'] = {'create': False}
        return action

    def action_open_products(self):
        self.ensure_one()
        action = self.env['ir.actions.act_window']._for_xml_id('prisma_shopify_connector.action_shopify_product_binding')
        action['domain'] = [('store_id', '=', self.id)]
        return action

    def _notify(self, message, kind='success'):
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {'message': message, 'type': kind, 'sticky': False,
                       'next': {'type': 'ir.actions.act_window_close'}},
        }

    # ------------------------------------------------------------------ crons
    @api.model
    def _cron_import_orders(self):
        for store in self.search([('state', '=', 'connected'), ('sync_active', '=', True),
                                  ('auto_import_orders', '=', True)]):
            try:
                store = store.with_company(store.company_id)
                store.env['shopify.order.import'].queue_orders(store)
            except ShopifyError as exc:
                _logger.warning('Shopify %s: order poll failed: %s', store.domain, exc)
        self.env['shopify.job']._trigger_worker()

    @api.model
    def _cron_import_products(self):
        for store in self.search([('state', '=', 'connected'), ('sync_active', '=', True),
                                  ('auto_import_products', '=', True)]):
            try:
                store = store.with_company(store.company_id)
                store.env['shopify.product.import'].queue_products(store)
            except ShopifyError as exc:
                _logger.warning('Shopify %s: product poll failed: %s', store.domain, exc)
        self.env['shopify.job']._trigger_worker()

    @api.model
    def _cron_export_stock(self):
        for store in self.search([('state', '=', 'connected'), ('sync_active', '=', True), ('export_stock_auto', '=', True)]):
            try:
                store = store.with_company(store.company_id)
                store.env['shopify.stock.export'].export_store(store)
            except ShopifyError as exc:
                _logger.warning('Shopify %s: stock export failed: %s', store.domain, exc)

    @api.model
    def _cron_import_customers(self):
        for store in self.search([('state', '=', 'connected'), ('sync_active', '=', True), ('import_customers_auto', '=', True)]):
            try:
                store = store.with_company(store.company_id)
                store.env['shopify.customer.sync'].queue_customers(store)
            except ShopifyError as exc:
                _logger.warning('Shopify %s: customer poll failed: %s', store.domain, exc)
        self.env['shopify.job']._trigger_worker()

    @api.model
    def _cron_export_prices(self):
        for store in self.search([('state', '=', 'connected'), ('sync_active', '=', True), ('export_prices_auto', '=', True),
                                  ('price_pricelist_id', '!=', False)]):
            try:
                store = store.with_company(store.company_id)
                store.env['shopify.product.export'].export_prices(store)
            except ShopifyError as exc:
                _logger.warning('Shopify %s: price export failed: %s', store.domain, exc)

    @api.model
    def _cron_import_payouts(self):
        for store in self.search([('state', '=', 'connected'), ('sync_active', '=', True), ('import_payouts', '=', True)]):
            try:
                store = store.with_company(store.company_id)
                store.env['shopify.payout.import'].queue_payouts(store)
            except ShopifyError as exc:
                _logger.warning('Shopify %s: payout poll failed: %s', store.domain, exc)
        self.env['shopify.job']._trigger_worker()

    @api.model
    def _cron_check_webhooks(self):
        for store in self.search([('state', '=', 'connected'), ('sync_active', '=', True), ('use_webhooks', '=', True)]):
            try:
                store.action_check_webhooks()
            except ShopifyError as exc:
                store.sudo().write({'webhook_state': 'missing', 'webhook_checked_at': fields.Datetime.now()})
                _logger.warning('Shopify %s: webhook check failed: %s', store.domain, exc)
