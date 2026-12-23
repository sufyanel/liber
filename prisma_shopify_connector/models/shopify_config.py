from odoo import _, api, fields, models
from odoo.exceptions import ValidationError

PREFIX = 'prisma_shopify.'

# key: (type, default). Every value can be changed in Settings > Shopify.
DEFAULTS = {
    'max_attempts': ('int', 5),
    'max_transient': ('int', 30),
    'backoff_minutes': ('str', '1,5,15,60,180'),
    'stuck_minutes': ('int', 30),
    'time_budget': ('int', 240),
    'job_retention_days': ('int', 30),
    'log_retention_days': ('int', 14),
    'rounding_limit': ('float', 1.0),
    'log_api_calls': ('bool', False),
    'default_api_version': ('str', '2026-10'),
    'app_client_id': ('str', ''),
    'app_client_secret': ('str', ''),
    'app_optional_scopes': ('bool', True),
}

# settings field -> (cron xml id, interval type)
CRONS = {
    'cron_queue': ('prisma_shopify_connector.cron_process_jobs', 'minutes'),
    'cron_orders': ('prisma_shopify_connector.cron_import_orders', 'minutes'),
    'cron_products': ('prisma_shopify_connector.cron_import_products', 'hours'),
    'cron_customers': ('prisma_shopify_connector.cron_import_customers', 'hours'),
    'cron_stock': ('prisma_shopify_connector.cron_export_stock', 'minutes'),
    'cron_prices': ('prisma_shopify_connector.cron_export_prices', 'hours'),
    'cron_payouts': ('prisma_shopify_connector.cron_import_payouts', 'hours'),
    'cron_webhooks': ('prisma_shopify_connector.cron_check_webhooks', 'hours'),
}


class ShopifyConfig(models.AbstractModel):
    _name = 'shopify.config'
    _description = 'Shopify global settings'

    @api.model
    def get(self, key):
        kind, default = DEFAULTS[key]
        Param = self.env['ir.config_parameter'].sudo()
        getter = {'int': Param.get_int, 'float': Param.get_float, 'bool': Param.get_bool, 'str': Param.get_str}[kind]
        value = getter(PREFIX + key, default)
        if kind == 'str' and not value:
            return default
        return value

    @api.model
    def app_credentials(self):
        """Client ID and secret of the Shopify app used to connect stores from Odoo."""
        return self.get('app_client_id') or False, self.get('app_client_secret') or False

    @api.model
    def base_url(self):
        return (self.env['ir.config_parameter'].sudo().get_str('web.base.url') or '').rstrip('/')

    @api.model
    def app_scopes(self):
        from ..lib import queries as Q
        scopes = list(Q.REQUIRED_SCOPES)
        if self.get('app_optional_scopes'):
            scopes += [s for s in Q.OPTIONAL_SCOPES if s not in scopes]
        return scopes

    @api.model
    def backoff(self):
        try:
            values = [int(v) for v in str(self.get('backoff_minutes')).split(',') if v.strip()]
        except ValueError:
            values = []
        return values or [1, 5, 15, 60, 180]


class ResConfigSettings(models.TransientModel):
    _inherit = 'res.config.settings'

    # ------------------------------------------------------------------ Shopify app
    shopify_app_client_id = fields.Char('Client ID', config_parameter=PREFIX + 'app_client_id')
    shopify_app_client_secret = fields.Char('Client secret', config_parameter=PREFIX + 'app_client_secret')
    shopify_app_optional_scopes = fields.Boolean('Also ask for optional permissions',
                                                 config_parameter=PREFIX + 'app_optional_scopes', default=True,
                                                 help='Payouts, old orders, sending customers and cancelling orders.')
    shopify_app_url = fields.Char('App URL', compute='_compute_shopify_app_urls')
    shopify_redirect_url = fields.Char('Allowed redirection URL', compute='_compute_shopify_app_urls')
    shopify_app_scope_text = fields.Char('Scopes', compute='_compute_shopify_app_urls')
    shopify_app_ready = fields.Boolean(compute='_compute_shopify_app_urls')
    shopify_https = fields.Boolean(compute='_compute_shopify_app_urls')

    # ------------------------------------------------------------------ store being set up
    shopify_store_id = fields.Many2one(
        'shopify.store', 'Store', default=lambda s: s._default_shopify_store(),
        domain="[('company_id', '=', company_id)]",
        help='The settings below belong to this store. Each store keeps its own.')
    shopify_store_count = fields.Integer(compute='_compute_shopify_store_count')
    shopify_state = fields.Selection(related='shopify_store_id.state')
    shopify_shop_name = fields.Char(related='shopify_store_id.shop_name')
    shopify_domain = fields.Char(related='shopify_store_id.domain')
    shopify_auth_type = fields.Selection(related='shopify_store_id.auth_type')
    shopify_granted_scopes = fields.Char(related='shopify_store_id.granted_scopes')
    shopify_missing_scopes = fields.Text(related='shopify_store_id.missing_scopes')
    shopify_connected_at = fields.Datetime(related='shopify_store_id.connected_at')
    shopify_sync_active = fields.Boolean(related='shopify_store_id.sync_active', readonly=False)
    shopify_webhooks_wanted = fields.Boolean(related='shopify_store_id.webhooks_wanted', readonly=False)
    shopify_webhook_state = fields.Selection(related='shopify_store_id.webhook_state')
    shopify_use_webhooks = fields.Boolean(related='shopify_store_id.use_webhooks')
    shopify_auto_import_orders = fields.Boolean(related='shopify_store_id.auto_import_orders', readonly=False)
    shopify_auto_import_products = fields.Boolean(related='shopify_store_id.auto_import_products', readonly=False)
    shopify_import_orders_from = fields.Datetime(related='shopify_store_id.import_orders_from', readonly=False)
    shopify_import_paid = fields.Boolean(related='shopify_store_id.import_paid', readonly=False)
    shopify_import_partially_paid = fields.Boolean(related='shopify_store_id.import_partially_paid', readonly=False)
    shopify_import_authorized = fields.Boolean(related='shopify_store_id.import_authorized', readonly=False)
    shopify_import_pending = fields.Boolean(related='shopify_store_id.import_pending', readonly=False)
    shopify_import_unfulfilled = fields.Boolean(related='shopify_store_id.import_unfulfilled', readonly=False)
    shopify_import_partially_fulfilled = fields.Boolean(related='shopify_store_id.import_partially_fulfilled', readonly=False)
    shopify_import_fulfilled = fields.Boolean(related='shopify_store_id.import_fulfilled', readonly=False)
    shopify_import_pos_orders = fields.Boolean(related='shopify_store_id.import_pos_orders', readonly=False)
    shopify_import_test_orders = fields.Boolean(related='shopify_store_id.import_test_orders', readonly=False)
    shopify_order_name_mode = fields.Selection(related='shopify_store_id.order_name_mode', readonly=False)
    shopify_order_prefix = fields.Char(related='shopify_store_id.order_prefix', readonly=False)
    shopify_warehouse_id = fields.Many2one(related='shopify_store_id.warehouse_id', readonly=False)
    shopify_team_id = fields.Many2one(related='shopify_store_id.team_id', readonly=False)
    shopify_user_id = fields.Many2one(related='shopify_store_id.user_id', readonly=False)
    shopify_payment_term_id = fields.Many2one(related='shopify_store_id.payment_term_id', readonly=False)
    shopify_pricelist_id = fields.Many2one(related='shopify_store_id.pricelist_id', readonly=False)
    shopify_currency_mode = fields.Selection(related='shopify_store_id.currency_mode', readonly=False)
    shopify_risk_hold = fields.Selection(related='shopify_store_id.risk_hold', readonly=False)
    shopify_sync_order_tags = fields.Boolean(related='shopify_store_id.sync_order_tags', readonly=False)
    shopify_note_mode = fields.Selection(related='shopify_store_id.note_mode', readonly=False)
    shopify_fallback_partner_id = fields.Many2one(related='shopify_store_id.fallback_partner_id', readonly=False)
    shopify_create_products = fields.Boolean(related='shopify_store_id.create_products', readonly=False)
    shopify_tax_mode = fields.Selection(related='shopify_store_id.tax_mode', readonly=False)
    shopify_fiscal_position_id = fields.Many2one(related='shopify_store_id.fiscal_position_id', readonly=False)
    shopify_analytic_account_id = fields.Many2one(related='shopify_store_id.analytic_account_id', readonly=False)
    shopify_shipping_product_id = fields.Many2one(related='shopify_store_id.shipping_product_id', readonly=False)
    shopify_discount_product_id = fields.Many2one(related='shopify_store_id.discount_product_id', readonly=False)
    shopify_tip_product_id = fields.Many2one(related='shopify_store_id.tip_product_id', readonly=False)
    shopify_gift_card_product_id = fields.Many2one(related='shopify_store_id.gift_card_product_id', readonly=False)
    shopify_import_refunds = fields.Boolean(related='shopify_store_id.import_refunds', readonly=False)
    shopify_refund_returns = fields.Boolean(related='shopify_store_id.refund_returns', readonly=False)
    shopify_validate_returns = fields.Boolean(related='shopify_store_id.validate_returns', readonly=False)
    shopify_cancel_in_shopify = fields.Boolean(related='shopify_store_id.cancel_in_shopify', readonly=False)
    shopify_cancel_reason = fields.Selection(related='shopify_store_id.cancel_reason', readonly=False)
    shopify_cancel_restock = fields.Boolean(related='shopify_store_id.cancel_restock', readonly=False)
    shopify_cancel_refund = fields.Boolean(related='shopify_store_id.cancel_refund', readonly=False)
    shopify_cancel_notify = fields.Boolean(related='shopify_store_id.cancel_notify', readonly=False)
    shopify_create_customers = fields.Boolean(related='shopify_store_id.create_customers', readonly=False)
    shopify_customer_match = fields.Selection(related='shopify_store_id.customer_match', readonly=False)
    shopify_customer_company = fields.Boolean(related='shopify_store_id.customer_company', readonly=False)
    shopify_customer_tags = fields.Boolean(related='shopify_store_id.customer_tags', readonly=False)
    shopify_import_customers_auto = fields.Boolean(related='shopify_store_id.import_customers_auto', readonly=False)
    shopify_product_match = fields.Selection(related='shopify_store_id.product_match', readonly=False)
    shopify_import_images = fields.Boolean(related='shopify_store_id.import_images', readonly=False)
    shopify_import_tags = fields.Boolean(related='shopify_store_id.import_tags', readonly=False)
    shopify_category_from_type = fields.Boolean(related='shopify_store_id.category_from_type', readonly=False)
    shopify_product_category_id = fields.Many2one(related='shopify_store_id.product_category_id', readonly=False)
    shopify_archive_deleted = fields.Boolean(related='shopify_store_id.archive_deleted', readonly=False)
    shopify_metafield_keys = fields.Char(related='shopify_store_id.metafield_keys', readonly=False)
    shopify_upd_name = fields.Boolean(related='shopify_store_id.upd_name', readonly=False)
    shopify_upd_price = fields.Boolean(related='shopify_store_id.upd_price', readonly=False)
    shopify_upd_cost = fields.Boolean(related='shopify_store_id.upd_cost', readonly=False)
    shopify_upd_weight = fields.Boolean(related='shopify_store_id.upd_weight', readonly=False)
    shopify_upd_sku = fields.Boolean(related='shopify_store_id.upd_sku', readonly=False)
    shopify_upd_barcode = fields.Boolean(related='shopify_store_id.upd_barcode', readonly=False)
    shopify_upd_type = fields.Boolean(related='shopify_store_id.upd_type', readonly=False)
    shopify_upd_description = fields.Boolean(related='shopify_store_id.upd_description', readonly=False)
    shopify_track_inventory = fields.Selection(related='shopify_store_id.track_inventory', readonly=False)
    shopify_export_status = fields.Selection(related='shopify_store_id.export_status', readonly=False)
    shopify_export_vendor = fields.Char(related='shopify_store_id.export_vendor', readonly=False)
    shopify_export_type_from_category = fields.Boolean(related='shopify_store_id.export_type_from_category', readonly=False)
    shopify_price_pricelist_id = fields.Many2one(related='shopify_store_id.price_pricelist_id', readonly=False)
    shopify_compare_pricelist_id = fields.Many2one(related='shopify_store_id.compare_pricelist_id', readonly=False)
    shopify_export_prices_auto = fields.Boolean(related='shopify_store_id.export_prices_auto', readonly=False)
    shopify_stock_source = fields.Selection(related='shopify_store_id.stock_source', readonly=False)
    shopify_stock_buffer = fields.Float(related='shopify_store_id.stock_buffer', readonly=False)
    shopify_export_stock_auto = fields.Boolean(related='shopify_store_id.export_stock_auto', readonly=False)
    shopify_export_fulfillment = fields.Boolean(related='shopify_store_id.export_fulfillment', readonly=False)
    shopify_notify_customer = fields.Boolean(related='shopify_store_id.notify_customer', readonly=False)
    shopify_validate_fulfilled = fields.Boolean(related='shopify_store_id.validate_fulfilled', readonly=False)
    shopify_default_carrier_id = fields.Many2one(related='shopify_store_id.default_carrier_id', readonly=False)
    shopify_import_payouts = fields.Boolean(related='shopify_store_id.import_payouts', readonly=False)
    shopify_payout_journal_id = fields.Many2one(related='shopify_store_id.payout_journal_id', readonly=False)
    shopify_payout_line_mode = fields.Selection(related='shopify_store_id.payout_line_mode', readonly=False)
    shopify_responsible_user_id = fields.Many2one(related='shopify_store_id.responsible_user_id', readonly=False)
    shopify_notify_on_attention = fields.Boolean(related='shopify_store_id.notify_on_attention', readonly=False)
    shopify_wf_confirm_order = fields.Boolean(related='shopify_store_id.default_workflow_id.confirm_order', readonly=False)
    shopify_wf_create_invoice = fields.Boolean(related='shopify_store_id.default_workflow_id.create_invoice', readonly=False)
    shopify_wf_post_invoice = fields.Boolean(related='shopify_store_id.default_workflow_id.post_invoice', readonly=False)
    shopify_wf_register_payment = fields.Boolean(related='shopify_store_id.default_workflow_id.register_payment', readonly=False)
    shopify_wf_journal_id = fields.Many2one(related='shopify_store_id.default_workflow_id.journal_id', readonly=False)
    shopify_wf_sale_journal_id = fields.Many2one(related='shopify_store_id.default_workflow_id.sale_journal_id', readonly=False)
    shopify_wf_send_invoice_email = fields.Boolean(related='shopify_store_id.default_workflow_id.send_invoice_email', readonly=False)

    shopify_max_attempts = fields.Integer('Failures before a job needs attention', config_parameter=PREFIX + 'max_attempts', default=5)
    shopify_max_transient = fields.Integer('Timeouts tolerated per job', config_parameter=PREFIX + 'max_transient', default=30)
    shopify_backoff_minutes = fields.Char('Wait between retries (minutes)', config_parameter=PREFIX + 'backoff_minutes',
                                          default='1,5,15,60,180',
                                          help='Comma separated. The last value is used for any later retry.')
    shopify_stuck_minutes = fields.Integer('Release jobs running longer than (minutes)', config_parameter=PREFIX + 'stuck_minutes', default=30)
    shopify_time_budget = fields.Integer('Seconds per queue run', config_parameter=PREFIX + 'time_budget', default=240)
    shopify_job_retention_days = fields.Integer('Keep finished jobs (days)', config_parameter=PREFIX + 'job_retention_days', default=30)
    shopify_log_retention_days = fields.Integer('Keep API log (days)', config_parameter=PREFIX + 'log_retention_days', default=14)
    shopify_rounding_limit = fields.Float('Largest rounding line', config_parameter=PREFIX + 'rounding_limit', default=1.0,
                                          help='Bigger differences between Odoo and Shopify totals stop the order for review.')
    shopify_log_api_calls = fields.Boolean('Keep a log of every API call', config_parameter=PREFIX + 'log_api_calls')
    shopify_default_api_version = fields.Char('API version for new stores', config_parameter=PREFIX + 'default_api_version',
                                              default='2026-10')

    shopify_cron_queue = fields.Integer('Process the queue every (minutes)')
    shopify_cron_queue_active = fields.Boolean('Process the queue')
    shopify_cron_orders = fields.Integer('Check orders every (minutes)')
    shopify_cron_orders_active = fields.Boolean('Check orders')
    shopify_cron_products = fields.Integer('Check products every (hours)')
    shopify_cron_products_active = fields.Boolean('Check products')
    shopify_cron_customers = fields.Integer('Check customers every (hours)')
    shopify_cron_customers_active = fields.Boolean('Check customers')
    shopify_cron_stock = fields.Integer('Send stock every (minutes)')
    shopify_cron_stock_active = fields.Boolean('Send stock')
    shopify_cron_prices = fields.Integer('Send prices every (hours)')
    shopify_cron_prices_active = fields.Boolean('Send prices')
    shopify_cron_payouts = fields.Integer('Read payouts every (hours)')
    shopify_cron_payouts_active = fields.Boolean('Read payouts')
    shopify_cron_webhooks = fields.Integer('Check webhooks every (hours)')
    shopify_cron_webhooks_active = fields.Boolean('Check webhooks')

    @api.model
    def _default_shopify_store(self):
        return self.env['shopify.store'].search([('company_id', '=', self.env.company.id)], limit=1)

    def _compute_shopify_store_count(self):
        count = self.env['shopify.store'].search_count([('company_id', '=', self.env.company.id)])
        for rec in self:
            rec.shopify_store_count = count

    @api.depends('shopify_app_client_id', 'shopify_app_client_secret', 'shopify_app_optional_scopes')
    def _compute_shopify_app_urls(self):
        Config = self.env['shopify.config']
        base = Config.base_url()
        for rec in self:
            rec.shopify_app_url = f'{base}/shopify/install'
            rec.shopify_redirect_url = f'{base}/shopify/oauth/callback'
            scopes = list(Config.app_scopes())
            if not rec.shopify_app_optional_scopes:
                from ..lib import queries as Q
                scopes = list(Q.REQUIRED_SCOPES)
            rec.shopify_app_scope_text = ','.join(scopes)
            rec.shopify_app_ready = bool(rec.shopify_app_client_id and rec.shopify_app_client_secret)
            rec.shopify_https = base.startswith('https://')

    def action_shopify_connect(self):
        self.ensure_one()
        self.execute()
        return self.env['shopify.connect.wizard'].open_wizard()

    def action_shopify_reconnect(self):
        self.ensure_one()
        self.execute()
        return self.shopify_store_id.action_connect()

    def action_shopify_disconnect(self):
        self.ensure_one()
        return self.shopify_store_id.action_disconnect()

    def action_shopify_test(self):
        self.ensure_one()
        self.execute()
        return self.shopify_store_id.action_test_connection()

    def _shopify_open(self, method):
        self.ensure_one()
        self.execute()
        return getattr(self.shopify_store_id, method)()

    def action_shopify_rules(self):
        return self._shopify_list('shopify.order.rule', _('Order rules'))

    def action_shopify_shipping_maps(self):
        return self._shopify_list('shopify.shipping.map', _('Shipping methods'))

    def action_shopify_tax_maps(self):
        return self._shopify_list('shopify.tax.map', _('Taxes'))

    def action_shopify_field_maps(self):
        return self._shopify_list('shopify.field.map', _('Extra fields'))

    def action_shopify_locations(self):
        return self._shopify_list('shopify.location', _('Locations'))

    def action_shopify_gateways(self):
        return self._shopify_list('shopify.gateway', _('Payment gateways'))

    def _shopify_list(self, model, title):
        self.ensure_one()
        self.execute()
        store = self.shopify_store_id
        return {'type': 'ir.actions.act_window', 'res_model': model, 'name': f'{title}: {store.name}',
                'view_mode': 'list', 'domain': [('store_id', '=', store.id)],
                'context': {'default_store_id': store.id, 'active_test': False}}

    def action_shopify_import_locations(self):
        return self._shopify_open('action_import_locations')

    def action_shopify_check_stock(self):
        return self._shopify_open('action_check_stock')

    def action_shopify_export_stock(self):
        return self._shopify_open('action_export_stock')

    def action_shopify_import_stock(self):
        return self._shopify_open('action_import_stock')

    def action_shopify_export_prices(self):
        return self._shopify_open('action_export_prices')

    def action_shopify_import_customers(self):
        return self._shopify_open('action_import_customers')

    def action_shopify_import_payouts(self):
        return self._shopify_open('action_import_payouts')

    def action_shopify_import(self):
        return self._shopify_open('action_open_import_wizard')

    def action_shopify_check_webhooks(self):
        return self._shopify_open('action_check_webhooks')

    @api.model
    def get_values(self):
        res = super().get_values()
        for name, (xmlid, _unit) in CRONS.items():
            cron = self.env.ref(xmlid, raise_if_not_found=False)
            if cron:
                cron = cron.sudo()
                res[f'shopify_{name}'] = cron.interval_number
                res[f'shopify_{name}_active'] = cron.active
        return res

    def set_values(self):
        super().set_values()
        for name, (xmlid, unit) in CRONS.items():
            cron = self.env.ref(xmlid, raise_if_not_found=False)
            if not cron:
                continue
            interval = self[f'shopify_{name}']
            if interval and interval < 1:
                raise ValidationError(_('Schedules must run at least every 1 %s.', unit))
            vals = {'active': self[f'shopify_{name}_active']}
            if interval:
                vals.update(interval_number=interval, interval_type=unit)
            cron.sudo().write(vals)

    @api.constrains('shopify_backoff_minutes')
    def _check_backoff(self):
        for rec in self:
            text = rec.shopify_backoff_minutes or ''
            if text and not all(v.strip().isdigit() for v in text.split(',')):
                raise ValidationError(_('Wait between retries must be whole minutes separated by commas.'))
