import base64
import hashlib
import hmac
import json
from unittest.mock import patch

from odoo.tests import HttpCase, tagged

from odoo.addons.prisma_shopify_connector.controllers.webhook import verify_hmac

from . import fake_shopify as F
from .common import ShopifyCase


@tagged('post_install', '-at_install')
class TestJobs(ShopifyCase):

    def test_retry_backoff_then_attention(self):
        job = self.env['shopify.job'].enqueue(self.store, 'product', 'gid://shopify/Product/1')
        Import = type(self.env['shopify.product.import'])
        with patch.object(Import, '_process_job', side_effect=RuntimeError('boom')):
            for attempt in range(1, 6):
                job.run()
                self.assertEqual(job.attempts, attempt)
            self.assertEqual(job.state, 'attention')
            self.assertEqual(job.error_kind, 'unexpected')
            self.assertIn('boom', job.message)

    def test_enqueue_refreshes_open_job(self):
        a = self.env['shopify.job'].enqueue(self.store, 'order', 'gid://shopify/Order/9', payload={'x': 1})
        b = self.env['shopify.job'].enqueue(self.store, 'order', 'gid://shopify/Order/9', payload={'x': 2})
        self.assertEqual(a, b)
        self.assertEqual(json.loads(b.payload), {'x': 2})

    def test_stuck_jobs_are_released(self):
        job = self.env['shopify.job'].enqueue(self.store, 'product', 'gid://shopify/Product/404')
        job.write({'state': 'running', 'started_at': '2020-01-01 00:00:00'})
        self.env['shopify.job']._cron_process()
        self.assertEqual(job.state, 'done', 'released and processed (product gone)')
        self.assertEqual(job.attempts, 0)

    def test_failed_job_rolls_back_its_changes(self):
        self.add_simple()
        self.import_products()
        node = F.order(60, '#3060', [F.line_item(601, 'gid://shopify/ProductVariant/2001', 'MUG-01', 1, 12.0)],
                       total_override=99.0)
        partners_before = self.env['res.partner'].search_count([])
        job = self.import_order_node(node)
        self.assertEqual(job.state, 'attention')
        self.assertEqual(self.env['res.partner'].search_count([]), partners_before, 'customer creation rolled back')

    def test_connection_and_locations(self):
        self.store.state = 'draft'
        self.store.action_test_connection()
        self.assertEqual(self.store.state, 'connected')
        self.assertEqual(self.store.shop_name, 'Prisma Test Shop')
        self.assertEqual(self.store.location_ids.name, 'Main warehouse')

    def test_register_webhooks(self):
        self.env['ir.config_parameter'].set_str('web.base.url', 'https://erp.example.com')
        from odoo.addons.prisma_shopify_connector.lib import queries as Q
        topics = len(Q.WEBHOOK_TOPICS)
        self.store.action_register_webhooks()
        self.assertEqual(len(self.fake.webhooks), topics)
        self.assertTrue(all(w['uri'].startswith('https://erp.example.com/shopify/webhook/') for w in self.fake.webhooks))
        self.store.action_register_webhooks()
        self.assertEqual(len(self.fake.webhooks), topics, 'not registered twice')
        self.store.action_remove_webhooks()
        self.assertEqual(self.fake.webhooks, [])

    def test_hmac(self):
        body = b'{"id": 1}'
        good = base64.b64encode(hmac.new(b'k', body, hashlib.sha256).digest()).decode()
        self.assertTrue(verify_hmac('k', body, good))
        self.assertFalse(verify_hmac('k', body + b' ', good))
        self.assertFalse(verify_hmac('', body, good))
        self.assertFalse(verify_hmac('k', body, None))

    def test_multi_company_rule(self):
        other = self.env['res.company'].create({'name': 'Other company'})
        user = self.env['res.users'].create({
            'name': 'Shop clerk', 'login': 'clerk', 'company_id': other.id, 'company_ids': [(6, 0, other.ids)],
            'group_ids': [(6, 0, [self.env.ref('prisma_shopify_connector.group_shopify_user').id])],
        })
        self.assertFalse(self.env['shopify.store'].with_user(user).search([('id', '=', self.store.id)]))

    def test_user_cannot_read_credentials(self):
        user = self.env['res.users'].create({
            'name': 'Clerk', 'login': 'clerk2',
            'group_ids': [(6, 0, [self.env.ref('prisma_shopify_connector.group_shopify_user').id])],
        })
        store = self.store.with_user(user)
        self.assertEqual(store.name, 'Test shop')
        self.assertNotIn('access_token', store.fields_get())
        # a user can still start an import: the work runs with full rights
        self.add_simple()
        store.action_import_products()
        self.run_jobs()
        self.assertTrue(self.variant_product(2001))


@tagged('post_install', '-at_install')
class TestWebhookHttp(HttpCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.store = cls.env['shopify.store'].create({
            'name': 'Hook shop', 'domain': 'hook-shop', 'auth_type': 'token', 'access_token': 'shpat_test',
            'client_secret': 'hook_secret',
        })

    def post(self, body, secret='hook_secret', topic='orders/create', webhook_id='w-1'):
        raw = json.dumps(body).encode()
        sig = base64.b64encode(hmac.new(secret.encode(), raw, hashlib.sha256).digest()).decode()
        return self.url_open(f'/shopify/webhook/{self.store.webhook_token}', data=raw, headers={
            'Content-Type': 'application/json', 'X-Shopify-Hmac-Sha256': sig, 'X-Shopify-Topic': topic,
            'X-Shopify-Webhook-Id': webhook_id, 'X-Shopify-Shop-Domain': 'hook-shop.myshopify.com'})

    def test_signed_webhook_creates_job_once(self):
        body = {'id': 450789469, 'admin_graphql_api_id': 'gid://shopify/Order/450789469', 'name': '#9999'}
        resp = self.post(body)
        self.assertEqual(resp.status_code, 200)
        jobs = self.env['shopify.job'].search([('store_id', '=', self.store.id)])
        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs.shopify_id, 'gid://shopify/Order/450789469')
        self.assertEqual(jobs.topic, 'ORDERS_CREATE')
        self.assertEqual(jobs.reference, '#9999')
        again = self.post(body)
        self.assertEqual(again.text, 'Duplicate')
        self.assertEqual(self.env['shopify.job'].search_count([('store_id', '=', self.store.id)]), 1)

    def test_bad_signature_refused(self):
        resp = self.post({'id': 1}, secret='wrong')
        self.assertEqual(resp.status_code, 401)
        self.assertFalse(self.env['shopify.job'].search([('store_id', '=', self.store.id)]))

    def test_unknown_store(self):
        resp = self.url_open('/shopify/webhook/nope', data=b'{}', headers={'Content-Type': 'application/json'})
        self.assertEqual(resp.status_code, 404)

    def test_product_webhook(self):
        resp = self.post({'id': 632910392, 'title': 'IPod Nano'}, topic='products/update', webhook_id='w-2')
        self.assertEqual(resp.status_code, 200)
        job = self.env['shopify.job'].search([('store_id', '=', self.store.id)])
        self.assertEqual(job.kind, 'product')
        self.assertEqual(job.shopify_id, 'gid://shopify/Product/632910392')
