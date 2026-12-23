from odoo import _, api, fields, models
from odoo.exceptions import UserError

from ..lib.client import ShopifyError, normalize_domain

STEPS = [('shop', 'Shop'), ('access', 'Access'), ('stock', 'Locations'), ('orders', 'Orders'), ('done', 'Finish')]


class ShopifySetupWizard(models.TransientModel):
    """Connect a store in five short steps. Can be opened again on an existing store."""
    _name = 'shopify.setup.wizard'
    _description = 'Connect a Shopify store'

    step = fields.Selection(STEPS, default='shop', required=True)
    store_id = fields.Many2one('shopify.store')
    name = fields.Char('Store name')
    domain = fields.Char('Shop address', help='my-shop.myshopify.com, or only my-shop')
    company_id = fields.Many2one('res.company', default=lambda s: s.env.company, required=True)
    auth_type = fields.Selection([
        ('client_credentials', 'Client ID and secret (app made in the Dev Dashboard)'),
        ('token', 'Admin API access token (custom app made in the Shopify admin before 2026)'),
    ], default='client_credentials', required=True)
    client_id = fields.Char('Client ID')
    client_secret = fields.Char('Client secret')
    access_token = fields.Char('Admin API access token')
    check_result = fields.Text(readonly=True)
    check_ok = fields.Boolean(readonly=True)
    warehouse_id = fields.Many2one('stock.warehouse', domain="[('company_id', '=', company_id)]")
    location_ids = fields.One2many(related='store_id.location_ids', readonly=False)
    import_orders_from = fields.Datetime('Import orders placed after', default=fields.Datetime.now)
    workflow_preset = fields.Selection([
        ('confirm', 'Confirm the order'),
        ('invoice', 'Confirm and post the invoice'),
        ('paid', 'Confirm, post the invoice and register the payment'),
    ], 'For paid orders', default='confirm', required=True)
    journal_id = fields.Many2one('account.journal', 'Payment journal',
                                 domain="[('type', 'in', ('bank', 'cash')), ('company_id', '=', company_id)]")
    fallback_partner_id = fields.Many2one('res.partner', 'Fallback customer')
    register_webhooks = fields.Boolean('Register webhooks (needs a public https address)')
    import_products_now = fields.Boolean('Import products now', default=True)
    import_orders_now = fields.Boolean('Import orders now', default=True)
    import_stock_now = fields.Boolean('Set Odoo stock from Shopify once', help='Only for a first go-live when Shopify holds the right quantities.')
    webhook_possible = fields.Boolean(compute='_compute_webhook_possible')

    @api.model
    def default_get(self, fields_list):
        res = super().default_get(fields_list)
        store = self.env['shopify.store'].browse(res.get('store_id') or self.env.context.get('default_store_id'))
        if store:
            store = store.sudo()
            res.update(name=store.name, domain=store.domain, company_id=store.company_id.id, auth_type=store.auth_type,
                       client_id=store.client_id, access_token=store.access_token, warehouse_id=store.warehouse_id.id,
                       import_orders_from=store.import_orders_from, fallback_partner_id=store.fallback_partner_id.id)
        return res

    def _compute_webhook_possible(self):
        base = self.env['ir.config_parameter'].sudo().get_str('web.base.url')
        for wiz in self:
            wiz.webhook_possible = base.startswith('https://')

    def _reopen(self):
        return {'type': 'ir.actions.act_window', 'res_model': self._name, 'res_id': self.id, 'view_mode': 'form',
                'target': 'new', 'name': _('Connect a Shopify store'), 'context': dict(self.env.context)}

    # ------------------------------------------------------------------ steps
    def action_back(self):
        keys = [k for k, _label in STEPS]
        self.step = keys[max(0, keys.index(self.step) - 1)]
        return self._reopen()

    def action_next(self):
        handler = getattr(self, f'_leave_{self.step}')
        handler()
        keys = [k for k, _label in STEPS]
        self.step = keys[min(len(keys) - 1, keys.index(self.step) + 1)]
        return self._reopen()

    def _leave_shop(self):
        if not self.domain:
            raise UserError(_('Enter the shop address.'))
        self.domain = normalize_domain(self.domain)
        if not self.name:
            self.name = self.domain.split('.')[0].replace('-', ' ').title()

    def _store_vals(self):
        vals = {'name': self.name, 'domain': self.domain, 'company_id': self.company_id.id, 'auth_type': self.auth_type}
        if self.auth_type == 'client_credentials':
            vals.update(client_id=self.client_id, client_secret=self.client_secret or self.store_id.sudo().client_secret)
        else:
            vals['access_token'] = self.access_token
        return vals

    def action_check(self):
        """Save the credentials and test them, without leaving the step."""
        if self.auth_type == 'client_credentials' and not (self.client_id and (self.client_secret or self.store_id)):
            raise UserError(_('Enter the client ID and the client secret.'))
        if self.auth_type == 'token' and not self.access_token:
            raise UserError(_('Enter the Admin API access token.'))
        vals = self._store_vals()
        Store = self.env['shopify.store'].sudo()
        if self.store_id:
            self.store_id.sudo().write(vals)
        else:
            self.store_id = Store.create(vals)
        store = self.store_id.sudo()
        try:
            store.action_test_connection()
        except UserError as exc:
            self.write({'check_ok': False, 'check_result': str(exc)})
            return self._reopen()
        lines = [_('Connected to %(shop)s (%(cur)s, %(tz)s).', shop=store.shop_name, cur=store.shop_currency,
                   tz=store.shop_timezone),
                 _('%s locations found.', len(store.location_ids))]
        if store.missing_scopes:
            lines.append(store.missing_scopes)
        else:
            lines.append(_('All needed app scopes are granted.'))
        required_missing = bool(store.missing_scopes and store.missing_scopes.startswith(_('Required')))
        self.write({'check_ok': not required_missing, 'check_result': '\n'.join(lines)})
        if not self.warehouse_id:
            self.warehouse_id = self.env['stock.warehouse'].search([('company_id', '=', self.company_id.id)], limit=1)
        return self._reopen()

    def _leave_access(self):
        if not self.store_id or self.store_id.state != 'connected':
            raise UserError(_('Press Check connection first.'))
        if not self.check_ok:
            raise UserError(_('Some required app scopes are missing. Add them to the app in Shopify, '
                              'install the new version, then check again.'))

    def _leave_stock(self):
        store = self.store_id.sudo()
        store.warehouse_id = self.warehouse_id
        for loc in store.location_ids.filtered(lambda l: not l.warehouse_id and l.shopify_active):
            loc.warehouse_id = self.warehouse_id
        if not store.location_ids.filtered('warehouse_id'):
            raise UserError(_('Link at least one Shopify location to an Odoo warehouse.'))

    def _leave_orders(self):
        if self.workflow_preset == 'paid' and not self.journal_id:
            raise UserError(_('Choose the journal that receives Shopify payments.'))
        store = self.store_id.sudo()
        store.write({'import_orders_from': self.import_orders_from,
                     'fallback_partner_id': self.fallback_partner_id.id})
        store.default_workflow_id.write({
            'confirm_order': True,
            'create_invoice': self.workflow_preset in ('invoice', 'paid'),
            'post_invoice': self.workflow_preset in ('invoice', 'paid'),
            'register_payment': self.workflow_preset == 'paid',
            'journal_id': self.journal_id.id if self.workflow_preset == 'paid' else store.default_workflow_id.journal_id.id,
        })

    def action_finish(self):
        store = self.store_id.sudo()
        messages = []
        try:
            if self.register_webhooks and self.webhook_possible:
                store.action_register_webhooks()
                messages.append(_('webhooks registered'))
            if self.import_products_now:
                store.action_import_products()
                messages.append(_('products queued'))
            if self.import_stock_now:
                self.env['shopify.job'].search([('store_id', '=', store.id), ('kind', '=', 'product'),
                                                ('state', '=', 'pending')]).run()
                store.action_import_stock()
                messages.append(_('stock set from Shopify'))
            if self.import_orders_now:
                store.action_import_orders()
                messages.append(_('orders queued'))
        except ShopifyError as exc:
            raise UserError(_('The store is saved, but this step failed: %s', exc)) from exc
        store.setup_done = True
        store.message_post(body=_('Store connected with the setup assistant: %s.', ', '.join(messages) or _('done')))
        return {'type': 'ir.actions.act_window', 'res_model': 'shopify.store', 'res_id': store.id,
                'view_mode': 'form', 'target': 'current'}
