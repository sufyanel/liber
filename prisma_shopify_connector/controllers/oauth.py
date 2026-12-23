import logging
import secrets
import time
from urllib.parse import urlencode

from werkzeug.exceptions import Forbidden

from odoo import _, fields, http
from odoo.http import request

from ..lib.client import ShopifyError, authorize_url, exchange_code, normalize_domain, valid_shop, verify_query

_logger = logging.getLogger(__name__)

SESSION_KEY = 'shopify_oauth'
MAX_AGE = 15 * 60          # an approval must come back within 15 minutes
HMAC_MAX_AGE = 24 * 3600   # Shopify request timestamps older than this are refused
MANAGER = 'prisma_shopify_connector.group_shopify_manager'


def _test_base():
    """Address of a local copy of Shopify, used only by the tests. Empty in real use."""
    return request.env['ir.config_parameter'].sudo().get_str('prisma_shopify.oauth_test_base_url') or None


class ShopifyOAuth(http.Controller):

    # ------------------------------------------------------------------ Shopify opens the app
    @http.route('/shopify/install', type='http', auth='public', methods=['GET'], sitemap=False)
    def install(self, **params):
        """App URL of the Shopify app. Shopify sends the merchant here when the app is installed
        or opened from the Shopify admin."""
        _client_id, secret = request.env['shopify.config'].sudo().app_credentials()
        shop = normalize_domain(params.get('shop'))
        if not (secret and valid_shop(shop) and verify_query(params, secret) and self._fresh(params)):
            return request.make_response(_('This link is not valid. Open the app again from the Shopify admin.'),
                                         status=400)
        target = '/shopify/oauth/start?' + urlencode({'shop': shop})
        store = request.env['shopify.store'].sudo().search(
            [('domain', '=', shop), ('state', '=', 'connected'), ('auth_type', '=', 'oauth')], limit=1)
        if store:
            target = f'/odoo/action-prisma_shopify_connector.action_shopify_store/{store.id}'
        if request.session.uid:
            return request.redirect(target, local=True)
        return request.redirect('/web/login?' + urlencode({'redirect': target}), local=True)

    # ------------------------------------------------------------------ Odoo starts the approval
    @http.route('/shopify/oauth/start', type='http', auth='user', methods=['GET'], sitemap=False)
    def start(self, shop=None, company=None, **_kw):
        env = request.env
        if not env.user.has_group(MANAGER):
            raise Forbidden(_('Only Shopify administrators can connect stores.'))
        shop = normalize_domain(shop)
        if not valid_shop(shop):
            return request.make_response(_('Not a Shopify shop address: %s', shop), status=400)
        Config = env['shopify.config'].sudo()
        client_id, secret = Config.app_credentials()
        if not (client_id and secret):
            return request.make_response(
                _('The Shopify app is not set up. Open Shopify, Configuration, Settings and fill in the app.'),
                status=400)
        company_id = int(company) if company and str(company).isdigit() else env.company.id
        if company_id not in env.user.company_ids.ids:
            company_id = env.company.id
        state = secrets.token_urlsafe(24)
        request.session[SESSION_KEY] = {'state': state, 'shop': shop, 'company': company_id, 'at': time.time()}
        url = authorize_url(shop, client_id, Config.app_scopes(), Config.base_url() + '/shopify/oauth/callback',
                            state, base_url=_test_base())
        return request.redirect(url, local=False)

    # ------------------------------------------------------------------ Shopify sends the user back
    @http.route('/shopify/oauth/callback', type='http', auth='user', methods=['GET'], sitemap=False)
    def callback(self, **params):
        env = request.env
        pending = request.session.pop(SESSION_KEY, None) or {}
        shop = normalize_domain(params.get('shop'))
        client_id, secret = env['shopify.config'].sudo().app_credentials()
        problem = None
        if params.get('error'):
            problem = _('Shopify did not approve the app: %s', params.get('error_description') or params['error'])
        elif not pending or pending.get('state') != params.get('state'):
            problem = _('This approval was not started from this Odoo session. Start again from Connect a store.')
        elif time.time() - pending.get('at', 0) > MAX_AGE:
            problem = _('The approval took too long. Start again from Connect a store.')
        elif not valid_shop(shop) or shop != pending.get('shop'):
            problem = _('Shopify answered for another shop (%s).', shop)
        elif not verify_query(params, secret) or not self._fresh(params):
            problem = _('The answer from Shopify could not be checked (bad signature).')
        elif not env.user.has_group(MANAGER):
            problem = _('Only Shopify administrators can connect stores.')
        if problem:
            _logger.warning('Shopify connect refused for %s: %s', shop, problem)
            return self._page(_('Not connected'), problem, ok=False)

        transport = env['shopify.store']._client_transport()
        try:
            token = exchange_code(shop, client_id, secret, params.get('code'), transport=transport,
                                  base_url=_test_base())
        except ShopifyError as exc:
            return self._page(_('Not connected'), str(exc), ok=False)

        store = self._save_store(env, shop, pending['company'], token)
        new_name = store.name == shop.split('.')[0].replace('-', ' ').title()
        try:
            store.action_test_connection()
            if new_name and store.shop_name:
                store.name = store.shop_name
        except Exception as exc:  # the store is saved; the form shows what went wrong
            _logger.warning('Shopify %s: first check after connecting failed: %s', shop, exc)
        return request.redirect(f'/odoo/action-prisma_shopify_connector.action_shopify_store/{store.id}', local=True)

    # ------------------------------------------------------------------ helpers
    def _fresh(self, params):
        try:
            return abs(time.time() - int(params.get('timestamp') or 0)) < HMAC_MAX_AGE
        except ValueError:
            return False

    def _save_store(self, env, shop, company_id, token):
        Store = env['shopify.store'].sudo().with_context(active_test=False)
        store = Store.search([('domain', '=', shop), ('company_id', '=', company_id)], limit=1)
        vals = {
            'domain': shop, 'company_id': company_id, 'auth_type': 'oauth', 'active': True,
            'granted_scopes': token['scope'], 'connected_at': fields.Datetime.now(), 'connected_by_id': env.uid,
            'access_token': False, 'cc_token': False, 'cc_token_expires': 0,
        }
        test_base = _test_base()
        if test_base:
            vals['api_base_url'] = test_base
        if store:
            store.with_context(shopify_no_webhook_sync=True).write(vals)
        else:
            vals['name'] = shop.split('.')[0].replace('-', ' ').title()
            store = Store.create(vals)
        env['shopify.store.token'].save_for(store, token['access_token'], token['expires_at'], token['refresh_token'],
                                            token['refresh_expires_at'], new_transaction=False)
        store.message_post(body=_('Connected to Shopify by %s.', env.user.name))
        return store

    def _page(self, title, message, ok=True):
        html = request.env['ir.qweb']._render('prisma_shopify_connector.oauth_result_page', {
            'title': title, 'message': message, 'ok': ok})
        return request.make_response(html, headers=[('Content-Type', 'text/html; charset=utf-8')],
                                     status=200 if ok else 400)
