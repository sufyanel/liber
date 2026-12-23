import base64
import hashlib
import hmac
import json
import time
from unittest.mock import patch
from urllib.parse import parse_qs, urlencode, urlparse

from odoo.tests import HttpCase, tagged

from ..lib.client import query_hmac, verify_query
from . import fake_shopify as F
from .common import ShopifyCase

TEST_BASE = 'https://fake-shopify.test'


def signed(params, secret='app_secret'):
    params = dict(params)
    params['hmac'] = query_hmac(params, secret)
    return params


@tagged('post_install', '-at_install')
class TestConnectOverHttp(HttpCase):
    """The whole approval round trip, as a browser would do it."""

    def setUp(self):
        super().setUp()
        self.fake = F.FakeShopify()
        Store = type(self.env['shopify.store'])
        for name, value in (('_client_transport', lambda s: self.fake), ('_client_sleep', lambda s: (lambda *_: None))):
            patcher = patch.object(Store, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        Param = self.env['ir.config_parameter']
        Param.set_str('prisma_shopify.app_client_id', 'app_client')
        Param.set_str('prisma_shopify.app_client_secret', 'app_secret')
        Param.set_str('prisma_shopify.oauth_test_base_url', TEST_BASE)
        self.authenticate('admin', 'admin')

    def _start(self, shop='prisma-test'):
        resp = self.url_open(f'/shopify/oauth/start?shop={shop}', allow_redirects=False)
        self.assertIn(resp.status_code, (302, 303), resp.text[:300])
        target = urlparse(resp.headers['Location'])
        self.assertEqual(f'{target.scheme}://{target.netloc}{target.path}', f'{TEST_BASE}/admin/oauth/authorize')
        return {k: v[0] for k, v in parse_qs(target.query).items()}

    def _callback(self, params):
        return self.url_open('/shopify/oauth/callback?' + urlencode(params), allow_redirects=False)

    def test_connect_round_trip(self):
        asked = self._start()
        self.assertEqual(asked['client_id'], 'app_client')
        self.assertIn('read_orders', asked['scope'].split(','))
        self.assertTrue(asked['redirect_uri'].endswith('/shopify/oauth/callback'))
        resp = self._callback(signed({'code': self.fake.issue_code(), 'shop': 'prisma-test.myshopify.com',
                                      'state': asked['state'], 'timestamp': str(int(time.time())),
                                      'host': 'YWRtaW4uc2hvcGlmeS5jb20vc3RvcmUvcHJpc21h'}))
        self.assertIn(resp.status_code, (302, 303), resp.text[:500])
        self.assertIn('/odoo/action-prisma_shopify_connector.action_shopify_store/', resp.headers['Location'])
        store = self.env['shopify.store'].search([('domain', '=', 'prisma-test.myshopify.com')])
        self.assertEqual((store.state, store.auth_type, store.shop_name), ('connected', 'oauth', 'Prisma Test Shop'))
        self.assertEqual(self.fake.oauth_requests[0]['expiring'], '1', 'asks for an expiring offline token')
        token = self.env['shopify.store.token'].sudo().search([('store_id', '=', store.id)])
        self.assertTrue(token.access_token.startswith('shpat_oauth_') and token.refresh_token.startswith('shprt_'))
        self.assertTrue(store.location_ids)
        # nothing else happened
        self.assertFalse(store.sync_active)
        self.assertFalse(self.fake.webhooks)
        self.assertFalse(self.env['shopify.job'].search([('store_id', '=', store.id)]))
        self.assertFalse(self.fake.ops('Orders') or self.fake.ops('Products'))

    def test_callback_refuses_forged_answers(self):
        asked = self._start()
        base = {'code': self.fake.issue_code(), 'shop': 'prisma-test.myshopify.com', 'state': asked['state'],
                'timestamp': str(int(time.time()))}
        bad_sig = dict(signed(base), hmac='0' * 64)
        self.assertEqual(self._callback(bad_sig).status_code, 400)
        # the state was used up by the refused answer: a correct one must start again
        self.assertEqual(self._callback(signed(base)).status_code, 400)
        asked = self._start()
        other_shop = signed(dict(base, state=asked['state'], shop='evil-shop.myshopify.com'))
        self.assertEqual(self._callback(other_shop).status_code, 400)
        asked = self._start()
        old = signed(dict(base, state=asked['state'], timestamp=str(int(time.time()) - 3 * 86400)))
        self.assertEqual(self._callback(old).status_code, 400)
        self.assertFalse(self.env['shopify.store'].search([('domain', '=', 'prisma-test.myshopify.com')]))

    def test_install_link_from_shopify(self):
        params = signed({'shop': 'prisma-test.myshopify.com', 'timestamp': str(int(time.time()))})
        resp = self.url_open('/shopify/install?' + urlencode(params), allow_redirects=False)
        self.assertIn(resp.status_code, (302, 303))
        self.assertIn('/shopify/oauth/start?shop=prisma-test.myshopify.com', resp.headers['Location'])
        bad = dict(params, hmac='abc')
        self.assertEqual(self.url_open('/shopify/install?' + urlencode(bad), allow_redirects=False).status_code, 400)

    def test_app_removed_in_shopify(self):
        store = self.env['shopify.store'].create({'name': 'S', 'domain': 'gone-shop', 'auth_type': 'oauth'})
        store.write({'state': 'connected', 'sync_active': True})
        self.env['shopify.store.token'].save_for(store, 'shpat_x', 0, new_transaction=False)
        body = json.dumps({'id': 1, 'myshopify_domain': 'gone-shop.myshopify.com'}).encode()
        sig = base64.b64encode(hmac.new(b'app_secret', body, hashlib.sha256).digest()).decode()
        resp = self.url_open(f'/shopify/webhook/{store.sudo().webhook_token}', data=body,
                             headers={'X-Shopify-Hmac-Sha256': sig, 'X-Shopify-Topic': 'app/uninstalled',
                                      'Content-Type': 'application/json'})
        self.assertEqual(resp.status_code, 200)
        store.invalidate_recordset()
        self.assertEqual((store.state, store.sync_active), ('disconnected', False))
        self.assertFalse(self.env['shopify.store.token'].sudo().search([('store_id', '=', store.id)]))

    def test_privacy_webhook(self):
        body = json.dumps({'shop_domain': 'x.myshopify.com', 'customer': {'id': 5}}).encode()
        sig = base64.b64encode(hmac.new(b'app_secret', body, hashlib.sha256).digest()).decode()
        ok = self.url_open('/shopify/compliance', data=body, headers={'X-Shopify-Hmac-Sha256': sig,
                                                                      'X-Shopify-Topic': 'customers/redact'})
        self.assertEqual(ok.status_code, 200)
        bad = self.url_open('/shopify/compliance', data=body, headers={'X-Shopify-Hmac-Sha256': 'x'})
        self.assertEqual(bad.status_code, 401)


@tagged('post_install', '-at_install')
class TestOAuthStore(ShopifyCase):
    """A store connected through the app: token refresh, disconnect, sync switch."""

    def setUp(self):
        super().setUp()
        Param = self.env['ir.config_parameter']
        Param.set_str('prisma_shopify.app_client_id', 'app_client')
        Param.set_str('prisma_shopify.app_client_secret', 'app_secret')
        self.store.write({'auth_type': 'oauth', 'access_token': False})
        self.fake.refresh_tokens['shprt_start'] = True
        self.fake.valid_tokens.add('shpat_live')
        Token = self.env['shopify.store.token']
        Token.forget(self.store)
        Token.save_for(self.store, 'shpat_live', time.time() + 3600, 'shprt_start', time.time() + 86400,
                       new_transaction=False)

    def test_query_hmac(self):
        params = {'shop': 'a.myshopify.com', 'timestamp': '1', 'code': 'c'}
        good = signed(params)
        self.assertTrue(verify_query(good, 'app_secret'))
        self.assertFalse(verify_query(dict(good, code='d'), 'app_secret'))
        self.assertFalse(verify_query(good, 'other'))
        self.assertFalse(verify_query(params, 'app_secret'))

    def test_token_used_then_refreshed_when_expired(self):
        self.store.action_test_connection()
        self.assertFalse(self.fake.oauth_requests, 'a valid token is used as it is')
        Token = self.env['shopify.store.token']
        Token.save_for(self.store, 'shpat_live', time.time() - 10, 'shprt_start', time.time() + 86400,
                       new_transaction=False)
        self.store.action_test_connection()
        self.assertEqual(self.fake.oauth_requests[-1]['grant_type'], 'refresh_token')
        token, expires, refresh = Token.read_for(self.store)
        self.assertTrue(token.startswith('shpat_oauth_') and refresh.startswith('shprt_'))
        self.assertGreater(expires, time.time() + 3000)
        self.assertNotIn('shprt_start', self.fake.refresh_tokens, 'the used refresh token is replaced')

    def test_refused_refresh_says_connect_again(self):
        Token = self.env['shopify.store.token']
        Token.forget(self.store)
        Token.save_for(self.store, 'shpat_dead', time.time() - 10, 'shprt_unknown', 0, new_transaction=False)
        with self.assertRaisesRegex(Exception, 'Connect the store again'):
            self.store.action_test_connection()

    def test_disconnect(self):
        self.env['ir.config_parameter'].set_str('web.base.url', 'https://erp.example.com')
        self.store.sync_active = True
        self.assertEqual(len(self.fake.webhooks), len(self.store._webhook_topics()))
        job = self.env['shopify.job'].enqueue(self.store, 'product', 'gid://shopify/Product/1')
        self.store.action_disconnect()
        self.assertTrue(self.fake.uninstalled)
        self.assertFalse(self.fake.webhooks)
        self.assertEqual((self.store.state, self.store.sync_active), ('disconnected', False))
        self.assertEqual(job.state, 'cancel')
        self.assertFalse(self.env['shopify.store.token'].read_for(self.store)[0])
        self.assertTrue(self.store.location_ids, 'data in Odoo stays')


@tagged('post_install', '-at_install')
class TestSyncSwitch(ShopifyCase):

    def test_switch_registers_and_removes_webhooks(self):
        self.env['ir.config_parameter'].set_str('web.base.url', 'https://erp.example.com')
        self.store.write({'sync_active': False, 'use_webhooks': False})
        self.store.sync_active = True
        topics = {w['topic'] for w in self.fake.webhooks}
        self.assertIn('APP_UNINSTALLED', topics)
        self.assertIn('ORDERS_CREATE', topics)
        self.store.webhooks_wanted = False
        self.assertFalse(self.fake.webhooks)
        self.store.webhooks_wanted = True
        self.assertTrue(self.fake.webhooks)
        self.store.sync_active = False
        self.assertFalse(self.fake.webhooks)

    def test_no_https_only_notes_it(self):
        self.env['ir.config_parameter'].set_str('web.base.url', 'http://localhost:8069')
        self.store.write({'sync_active': False, 'use_webhooks': False})
        self.store.sync_active = True
        self.assertFalse(self.fake.webhooks)
        self.assertIn('https', self.store.message_ids[:1].body)

    def test_schedules_skip_stores_with_sync_off(self):
        self.add_simple()
        self.fake.add_order(F.order(77, '#77', [F.line_item(771, 'gid://shopify/ProductVariant/2001', 'MUG-01', 1, 12.0)]))
        self.store.sync_active = False
        Store = self.env['shopify.store']
        Store._cron_import_orders()
        Store._cron_import_products()
        self.assertFalse(self.env['shopify.job'].search([('store_id', '=', self.store.id)]))
        self.store.write({'sync_active': True, 'auto_import_products': False})
        Store._cron_import_products()
        self.assertFalse(self.env['shopify.job'].search([('store_id', '=', self.store.id)]))
        Store._cron_import_orders()
        self.assertTrue(self.env['shopify.job'].search([('store_id', '=', self.store.id), ('kind', '=', 'order')]))
