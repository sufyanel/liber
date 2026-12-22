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
    def backoff(self):
        try:
            values = [int(v) for v in str(self.get('backoff_minutes')).split(',') if v.strip()]
        except ValueError:
            values = []
        return values or [1, 5, 15, 60, 180]


class ResConfigSettings(models.TransientModel):
    _inherit = 'res.config.settings'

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
