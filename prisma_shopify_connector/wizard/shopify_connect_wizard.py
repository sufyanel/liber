from urllib.parse import urlencode

from odoo import _, api, fields, models
from odoo.exceptions import UserError

from ..lib.client import normalize_domain, valid_shop
from ..models.shopify_config import PREFIX


class ShopifyConnectWizard(models.TransientModel):
    """Connect a store: type the shop address, approve the app in Shopify, done.

    The first time, the Shopify app itself is set up here (client ID and secret).
    Connecting only reads the shop details and its locations; nothing is imported or sent
    until sync is switched on in Settings.
    """
    _name = 'shopify.connect.wizard'
    _description = 'Connect a Shopify store'

    domain = fields.Char('Shop address', help='my-shop.myshopify.com, or only my-shop')
    company_id = fields.Many2one('res.company', default=lambda s: s.env.company, required=True)
    app_ready = fields.Boolean(compute='_compute_app')
    app_url = fields.Char('App URL', compute='_compute_app')
    redirect_url = fields.Char('Allowed redirection URL', compute='_compute_app')
    scope_text = fields.Char('Scopes', compute='_compute_app')
    https = fields.Boolean(compute='_compute_app')
    app_client_id = fields.Char('Client ID')
    app_client_secret = fields.Char('Client secret')
    method = fields.Selection([
        ('app', 'Approve the app in Shopify (recommended)'),
        ('client_credentials', 'Client ID and secret of an app in my own Shopify organization'),
        ('token', 'Admin API access token of an older custom app'),
    ], 'How to connect', default='app', required=True)
    client_id = fields.Char('App client ID')
    client_secret = fields.Char('App client secret')
    access_token = fields.Char('Admin API access token')

    @api.model
    def open_wizard(self, **context):
        return {'type': 'ir.actions.act_window', 'res_model': self._name, 'view_mode': 'form', 'target': 'new',
                'name': _('Connect a Shopify store'), 'context': context}

    @api.depends('app_client_id', 'app_client_secret')
    def _compute_app(self):
        Config = self.env['shopify.config']
        base = Config.base_url()
        client_id, secret = Config.app_credentials()
        for wiz in self:
            wiz.app_ready = bool(client_id and secret)
            wiz.app_url = f'{base}/shopify/install'
            wiz.redirect_url = f'{base}/shopify/oauth/callback'
            wiz.scope_text = ','.join(Config.app_scopes())
            wiz.https = base.startswith('https://')

    def _clean_domain(self):
        domain = normalize_domain(self.domain)
        if not valid_shop(domain):
            raise UserError(_('Enter the shop address, for example my-shop.myshopify.com.'))
        return domain

    def action_connect(self):
        self.ensure_one()
        domain = self._clean_domain()
        if self.method != 'app':
            return self._connect_with_credentials(domain)
        Param = self.env['ir.config_parameter'].sudo()
        if self.app_client_id:
            Param.set_str(PREFIX + 'app_client_id', self.app_client_id.strip())
        if self.app_client_secret:
            Param.set_str(PREFIX + 'app_client_secret', self.app_client_secret.strip())
        if not all(self.env['shopify.config'].app_credentials()):
            raise UserError(_('Enter the client ID and the client secret of the Shopify app first.'))
        return {'type': 'ir.actions.act_url', 'target': 'self',
                'url': '/shopify/oauth/start?' + urlencode({'shop': domain, 'company': self.company_id.id})}

    def _connect_with_credentials(self, domain):
        if self.method == 'client_credentials' and not (self.client_id and self.client_secret):
            raise UserError(_('Enter the client ID and the client secret.'))
        if self.method == 'token' and not self.access_token:
            raise UserError(_('Enter the Admin API access token.'))
        Store = self.env['shopify.store'].sudo().with_context(active_test=False)
        store = Store.search([('domain', '=', domain), ('company_id', '=', self.company_id.id)], limit=1)
        vals = {'domain': domain, 'company_id': self.company_id.id, 'auth_type': self.method, 'active': True}
        if self.method == 'client_credentials':
            vals.update(client_id=self.client_id.strip(), client_secret=self.client_secret.strip())
        else:
            vals['access_token'] = self.access_token.strip()
        if store:
            store.write(vals)
        else:
            store = Store.create(dict(vals, name=domain.split('.')[0].replace('-', ' ').title()))
        store.action_test_connection()
        store.write({'connected_at': fields.Datetime.now(), 'connected_by_id': self.env.uid})
        return {'type': 'ir.actions.act_window', 'res_model': 'shopify.store', 'res_id': store.id,
                'view_mode': 'form', 'target': 'current'}
