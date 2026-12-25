from odoo import _, api, fields, models
from odoo.exceptions import ValidationError

from .qbo_connection import QboConnection

PREFIX = 'prisma_qbo.'

# key: (type, default). Each one can be changed in Settings > QuickBooks.
DEFAULTS = {
    # the Intuit app made once at developer.intuit.com: every QuickBooks company connects through it
    'client_id': ('str', ''),
    'client_secret': ('str', ''),
    'client_id_sandbox': ('str', ''),
    'client_secret_sandbox': ('str', ''),
    'verifier_token': ('str', ''),
    'verifier_token_sandbox': ('str', ''),
    'redirect_url': ('str', ''),
    'authorize_url': ('str', 'https://appcenter.intuit.com/connect/oauth2'),
    'token_url': ('str', 'https://oauth.platform.intuit.com/oauth2/v1/tokens/bearer'),
    'revoke_url': ('str', 'https://developer.api.intuit.com/v2/oauth2/tokens/revoke'),
    'api_url': ('str', 'https://quickbooks.api.intuit.com'),
    'api_url_sandbox': ('str', 'https://sandbox-quickbooks.api.intuit.com'),
    'minor_version': ('int', 75),
    'timeout': ('int', 30),
    'retries': ('int', 3),
    'page_size': ('int', 1000),
    'max_attempts': ('int', 5),
    'max_transient': ('int', 30),
    'backoff_minutes': ('str', '1,5,15,60,180'),
    'stuck_minutes': ('int', 30),
    'time_budget': ('int', 240),
    'job_retention_days': ('int', 30),
    'log_retention_days': ('int', 40),
    'log_api_calls': ('bool', False),
    'cdc_overlap_minutes': ('int', 5),
    # tests and local servers only
    'test_base_url': ('str', ''),
}

# settings field -> (cron xml id, interval type)
CRONS = {
    'cron_queue': ('prisma_quickbooks_connector.cron_process_jobs', 'minutes'),
    'cron_send': ('prisma_quickbooks_connector.cron_send_documents', 'minutes'),
    'cron_changes': ('prisma_quickbooks_connector.cron_pull_changes', 'minutes'),
    'cron_lists': ('prisma_quickbooks_connector.cron_reference', 'hours'),
    'cron_balances': ('prisma_quickbooks_connector.cron_balances', 'days'),
    'cron_summaries': ('prisma_quickbooks_connector.cron_entry_summaries', 'days'),
    'cron_keep_alive': ('prisma_quickbooks_connector.cron_keep_alive', 'days'),
    'cron_daily_mail': ('prisma_quickbooks_connector.cron_daily_summary', 'days'),
}
CRON_HELP = {
    'cron_queue': 'work through the job queue',
    'cron_send': 'send posted documents waiting to go',
    'cron_changes': 'read changes made in QuickBooks',
    'cron_lists': 'read accounts, tax codes, terms and classes',
    'cron_balances': 'compare open balances',
    'cron_summaries': 'send journal summaries',
    'cron_keep_alive': 'renew the access before it lapses',
    'cron_daily_mail': 'email the daily summary',
}

# options of the chosen QuickBooks company shown in Settings: field names on qbo.connection
CONNECTION_OPTIONS = [
    'environment', 'sync_active', 'sync_from', 'use_webhooks', 'conflict_policy', 'export_trigger',
    'dir_customers', 'dir_vendors', 'dir_products', 'dir_invoices', 'dir_bills', 'dir_payments', 'dir_bill_payments',
    'dir_entries', 'dir_sales_receipts', 'dir_expenses', 'dir_estimates', 'dir_purchase_orders', 'dir_stock',
    'dir_attachments',
    'partner_match', 'name_format', 'customer_suffix', 'vendor_suffix', 'currency_customers', 'send_tax_id',
    'fr_location',
    'import_create_partners', 'partner_category_id', 'sub_customers',
    'item_mode', 'item_name_format', 'single_item_name', 'storable_as', 'product_match', 'export_cost',
    'export_sale_price', 'import_create_products', 'product_category_id', 'item_category_mode',
    'doc_number_mode', 'doc_number_prefix', 'duplicate_number', 'tax_mode', 'send_tax_amount', 'us_bill_tax',
    'discount_mode', 'total_tolerance', 'closed_books', 'cancel_policy', 'qbo_void_policy', 'sale_journal_ids',
    'purchase_journal_ids', 'send_email', 'fetch_pay_link', 'class_plan_id', 'location_plan_id',
    'online_card', 'online_bank', 'lookup_existing', 'location_source',
    'bill_payment_type', 'apply_credits', 'qbo_payment_policy', 'payment_journal_id', 'writeoff_max',
    'writeoff_account_id',
    'entry_journal_ids', 'entry_mode',
    'import_state', 'sale_journal_id', 'purchase_journal_id', 'misc_journal_id', 'import_create_accounts',
    'import_create_taxes', 'import_create_terms', 'import_create_analytic', 'import_from',
    'stock_location_ids',
    'responsible_user_id', 'notify_user_ids', 'notify_on_attention', 'activity_type_id', 'activity_deadline_days',
    'daily_summary', 'log_api_calls', 'alert_mode', 'alert_emails', 'pause_after', 'totals_check_days',
]
# shown in Settings, not changed from there
CONNECTION_INFO = ['state', 'realm_id', 'qbo_company_name', 'qbo_country', 'home_currency_id', 'multicurrency',
                   'automated_sales_tax', 'class_tracking', 'location_tracking', 'books_closed_until',
                   'token_status', 'job_attention_count', 'read_calls_month', 'setup_done', 'sending_paused']


FEATURES = {
    'reports': ('group_qbo_reports', 'QuickBooks: reports and checks',
                'QuickBooks reports, the trial balance check, balances that differ and journal summaries.'),
    'technical': ('group_qbo_technical', 'QuickBooks: technical menus',
                  'Sync activity, linked records and the call log, for whoever looks after the connection.'),
}


class QboConfig(models.AbstractModel):
    _name = 'qbo.config'
    _description = 'QuickBooks global settings'

    @api.model
    def feature(self, key):
        """True when the feature ``key`` is switched on in Settings > QuickBooks > Features."""
        group = self.env.ref(f'prisma_quickbooks_connector.{FEATURES[key][0]}', raise_if_not_found=False)
        users = self.env.ref('prisma_quickbooks_connector.group_qbo_user', raise_if_not_found=False)
        return bool(group and users) and group in users.sudo().all_implied_ids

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
    def base_url(self):
        test = self.get('test_base_url')
        if test:
            return test.rstrip('/')
        return (self.env['ir.config_parameter'].sudo().get_str('web.base.url') or '').rstrip('/')

    @api.model
    def redirect_url(self):
        return self.get('redirect_url') or f'{self.base_url()}/qbo/connect/callback'

    @api.model
    def backoff(self):
        try:
            values = [int(v) for v in str(self.get('backoff_minutes')).split(',') if v.strip()]
        except ValueError:
            values = []
        return values or [1, 5, 15, 60, 180]


class ResConfigSettings(models.TransientModel):
    _inherit = 'res.config.settings'

    for _key, (_group, _label, _help) in FEATURES.items():
        locals()[f'group_qbo_feature_{_key}'] = fields.Boolean(
            _label, implied_group=f'prisma_quickbooks_connector.{_group}',
            group='prisma_quickbooks_connector.group_qbo_user', help=_help)
    del _key, _group, _label, _help

    qbo_client_id = fields.Char('QuickBooks client ID (production)', config_parameter=PREFIX + 'client_id',
                                help='developer.intuit.com > your app > Keys and credentials > Production.')
    qbo_client_secret = fields.Char('QuickBooks client secret (production)', config_parameter=PREFIX + 'client_secret',
                                    help='Client secret of the production keys of your Intuit app. Keep it private.')
    qbo_client_id_sandbox = fields.Char('QuickBooks client ID (development)',
                                        config_parameter=PREFIX + 'client_id_sandbox',
                                        help='The development keys connect sandbox companies.')
    qbo_client_secret_sandbox = fields.Char('QuickBooks client secret (development)',
                                            config_parameter=PREFIX + 'client_secret_sandbox',
                                            help='Client secret of the development keys, for sandbox companies.')
    qbo_verifier_token = fields.Char('QuickBooks webhook verifier token (production)',
                                     config_parameter=PREFIX + 'verifier_token',
                                     help='Your app > Webhooks > Production. Odoo checks with it that each webhook '
                                          'comes from Intuit.')
    qbo_verifier_token_sandbox = fields.Char('QuickBooks webhook verifier token (development)',
                                             config_parameter=PREFIX + 'verifier_token_sandbox',
                                             help='Token Intuit signs sandbox webhooks with.')
    qbo_redirect_override = fields.Char('QuickBooks redirect URL used', config_parameter=PREFIX + 'redirect_url',
                                        help='Leave empty to use this database address. Fill it only behind a proxy '
                                             'that forwards the callback.')
    qbo_minor_version = fields.Integer('QuickBooks API minor version', config_parameter=PREFIX + 'minor_version',
                                       default=75,
                                       help='QuickBooks API minor version asked for; newer ones add fields.')
    qbo_page_size = fields.Integer('QuickBooks records read per call', config_parameter=PREFIX + 'page_size',
                                   default=1000,
                                   help='Records read per call; QuickBooks allows at most 1000.')
    qbo_max_attempts = fields.Integer('QuickBooks tries before a job needs attention',
                                      config_parameter=PREFIX + 'max_attempts', default=5,
                                      help='After this many failures a job stops retrying and waits in Needs '
                                           'attention.')
    qbo_backoff_minutes = fields.Char('QuickBooks wait between tries (minutes)',
                                      config_parameter=PREFIX + 'backoff_minutes', default='1,5,15,60,180',
                                      help='Minutes to wait before each new try, separated by commas.')
    qbo_timeout = fields.Integer('QuickBooks wait for an answer (seconds)', config_parameter=PREFIX + 'timeout',
                                 default=30,
                                 help='A call that takes longer is stopped and tried again later.')
    qbo_retries = fields.Integer('QuickBooks tries for each call', config_parameter=PREFIX + 'retries', default=3,
                                 help='Tries for one call before it counts as failed, for timeouts and busy answers.')
    qbo_job_retention_days = fields.Integer('QuickBooks keep finished jobs (days)',
                                            config_parameter=PREFIX + 'job_retention_days', default=30,
                                            help='Finished jobs older than this are deleted.')
    qbo_log_retention_days = fields.Integer('QuickBooks keep the call log (days)',
                                            config_parameter=PREFIX + 'log_retention_days', default=40,
                                            help='Call log lines older than this are deleted.')
    qbo_global_log = fields.Boolean('QuickBooks keep full calls, all companies',
                                    config_parameter=PREFIX + 'log_api_calls',
                                    help='Every call to every company is kept in full. Errors are always kept.')
    qbo_cdc_overlap = fields.Integer('QuickBooks overlap of change checks (minutes)',
                                     config_parameter=PREFIX + 'cdc_overlap_minutes', default=5,
                                     help='Each change check looks this many minutes before the last one, so nothing '
                                          'is missed.')
    qbo_connection_id = fields.Many2one('qbo.connection', 'QuickBooks company',
                                        default=lambda s: s._default_qbo_connection(),
                                        domain="[('company_id', '=', company_id)]",
                                        help='The options below belong to this QuickBooks company.')
    qbo_connection_count = fields.Integer(compute='_compute_qbo_connection_count',
                                          help='Number of QuickBooks companies.')
    qbo_callback_address = fields.Char('QuickBooks redirect URL', compute='_compute_qbo_addresses',
                                       help='Paste in the Redirect URIs of the Intuit app.')
    qbo_webhook_address = fields.Char('QuickBooks webhook URL', compute='_compute_qbo_addresses',
                                      help='Paste in the Webhooks page of the Intuit app.')
    qbo_disconnect_address = fields.Char('QuickBooks disconnect URL', compute='_compute_qbo_addresses',
                                         help='Paste in the Disconnect URL of the Intuit app.')
    qbo_launch_address = fields.Char('QuickBooks launch URL', compute='_compute_qbo_addresses',
                                     help='Paste in the Launch URL of the Intuit app.')
    qbo_app_ready = fields.Boolean(compute='_compute_qbo_addresses',
                                   help='Client ID and secret are filled in, so companies can be connected.')

    for _cron in CRONS:
        locals()[f'qbo_{_cron}'] = fields.Integer(
            f'QuickBooks: {CRON_HELP[_cron]} every', help=f'How often, in {CRONS[_cron][1]}, to {CRON_HELP[_cron]}.')
        locals()[f'qbo_{_cron}_active'] = fields.Boolean(
            f'QuickBooks: {CRON_HELP[_cron]}',
            help='On: the schedule runs for every company. Off: it stops for every company.')
    del _cron

    # Company options: one related field each. Labels start with QuickBooks because res.config.settings
    # holds the settings of every app and Odoo warns when two fields share a label.
    _labels = set()
    for _name in CONNECTION_OPTIONS + CONNECTION_INFO:
        _source = QboConnection.__dict__[_name]
        _label = 'QuickBooks ' + (_source._args__.get('string') or _name.replace('_', ' ')).lower()
        if _label in _labels:
            _label = f'{_label} ({_name})'
        _labels.add(_label)
        locals()[f'qbo_{_name}'] = type(_source)(related=f'qbo_connection_id.{_name}',
                                                 readonly=_name in CONNECTION_INFO, string=_label)
    del _name, _source, _label, _labels

    @api.model
    def _default_qbo_connection(self):
        connection_id = self.env.context.get('default_qbo_connection_id')
        if connection_id:
            return self.env['qbo.connection'].browse(connection_id)
        return self.env['qbo.connection'].search([('company_id', '=', self.env.company.id)], limit=1)

    def _compute_qbo_connection_count(self):
        count = self.env['qbo.connection'].search_count([('company_id', '=', self.env.company.id)])
        for rec in self:
            rec.qbo_connection_count = count

    def _compute_qbo_addresses(self):
        config = self.env['qbo.config']
        base = config.base_url()
        ready = bool((config.get('client_id') and config.get('client_secret')) or
                     (config.get('client_id_sandbox') and config.get('client_secret_sandbox')))
        for rec in self:
            rec.qbo_callback_address = config.redirect_url()
            rec.qbo_webhook_address = f'{base}/qbo/webhook'
            rec.qbo_disconnect_address = f'{base}/qbo/disconnect'
            rec.qbo_launch_address = f'{base}/qbo/launch'
            rec.qbo_app_ready = ready

    @api.constrains('qbo_backoff_minutes')
    def _check_qbo_backoff(self):
        for rec in self:
            try:
                [int(v) for v in (rec.qbo_backoff_minutes or '1').split(',') if v.strip()]
            except ValueError as exc:
                raise ValidationError(
                    _('Write the waits as minutes separated by commas, for example 1,5,15,60.')) from exc

    @api.model
    def default_get(self, fields_list):
        vals = super().default_get(fields_list)
        for key, (xmlid, _unit) in CRONS.items():
            cron = self.env.ref(xmlid, raise_if_not_found=False)
            if cron:
                vals[f'qbo_{key}'] = cron.sudo().interval_number
                vals[f'qbo_{key}_active'] = cron.sudo().active
        return vals

    def set_values(self):
        super().set_values()
        for key, (xmlid, _unit) in CRONS.items():
            cron = self.env.ref(xmlid, raise_if_not_found=False)
            if not cron:
                continue
            number = self[f'qbo_{key}']
            active = self[f'qbo_{key}_active']
            vals = {}
            if number and number > 0 and cron.sudo().interval_number != number:
                vals['interval_number'] = number
            if cron.sudo().active != active:
                vals['active'] = active
            if vals:
                cron.sudo().write(vals)

    def _qbo_connection(self):
        self.ensure_one()
        if not self.qbo_connection_id:
            raise ValidationError(_('Choose a QuickBooks company first, or add one.'))
        return self.qbo_connection_id

    def action_qbo_new(self):
        connection = self.env['qbo.connection'].create({'company_id': self.env.company.id})
        return {'type': 'ir.actions.act_window', 'res_model': 'qbo.connection', 'res_id': connection.id,
                'view_mode': 'form', 'target': 'current'}

    def action_qbo_connect(self):
        self.execute()
        return self._qbo_connection().action_connect()

    def action_qbo_open(self):
        return {'type': 'ir.actions.act_window', 'res_model': 'qbo.connection', 'res_id': self._qbo_connection().id,
                'view_mode': 'form', 'target': 'current'}

    def action_qbo_setup(self):
        self.execute()
        return self._qbo_connection().action_setup()

    def action_qbo_refresh(self):
        return self._qbo_connection().action_refresh_lists()

    def action_qbo_disconnect(self):
        return self._qbo_connection().action_disconnect()
