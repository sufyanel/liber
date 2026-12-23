from unittest.mock import patch

from odoo.tests.common import TransactionCase

from . import fake_shopify as F


class ShopifyCase(TransactionCase):
    """A connected store talking to a FakeShopify."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env = cls.env(context=dict(cls.env.context, tracking_disable=True))
        cls.company = cls.env.company
        cls.warehouse = cls.env['stock.warehouse'].search([('company_id', '=', cls.company.id)], limit=1)
        cls.usd = cls.env.ref('base.USD')
        cls.usd.active = True
        cls.journal_bank = cls.env['account.journal'].search(
            [('type', '=', 'bank'), ('company_id', '=', cls.company.id)], limit=1)
        cls.store = cls.env['shopify.store'].create({
            'name': 'Test shop',
            'domain': 'prisma-test',
            'auth_type': 'token',
            'access_token': 'shpat_test',
            'client_secret': 'webhook_secret_value',
            'warehouse_id': cls.warehouse.id,
            'import_orders_from': '2026-01-01 00:00:00',
            'import_images': False,
        })
        cls.store.state = 'connected'

    def setUp(self):
        super().setUp()
        self.fake = F.FakeShopify()
        self.sleeps = []
        Store = type(self.env['shopify.store'])
        p1 = patch.object(Store, '_client_transport', lambda s: self.fake)
        p2 = patch.object(Store, '_client_sleep', lambda s: self.sleeps.append)
        p1.start()
        p2.start()
        self.addCleanup(p1.stop)
        self.addCleanup(p2.stop)
        self.store.action_import_locations()
        self.location = self.store.location_ids[:1]
        self.location.warehouse_id = self.warehouse

    # ------------------------------------------------------------------ helpers
    def run_jobs(self):
        jobs = self.env['shopify.job'].search([('state', '=', 'pending')])
        jobs.run()
        return jobs

    def add_hat(self):
        """A product with two options and three variants."""
        node = F.product(100, 'Trucker Hat', [
            F.variant(1001, 'HAT-BLK-S', 25.0, [('Color', 'Black'), ('Size', 'S')], cost=8.5, weight=120),
            F.variant(1002, 'HAT-BLK-M', 25.0, [('Color', 'Black'), ('Size', 'M')], cost=8.5, weight=125),
            F.variant(1003, 'HAT-RED-M', 27.0, [('Color', 'Red'), ('Size', 'M')], cost=9.0, weight=125,
                      barcode='4006381333931'),
        ], options=[('Color', ['Black', 'Red']), ('Size', ['S', 'M'])])
        return self.fake.add_product(node)

    def add_simple(self, pid=200, vid=2001, sku='MUG-01', price=12.0, **kw):
        node = F.product(pid, kw.pop('title', 'Coffee Mug'), [F.variant(vid, sku, price, **kw)])
        return self.fake.add_product(node)

    def import_products(self):
        self.env['shopify.product.import'].queue_products(self.store)
        return self.run_jobs()

    def variant_product(self, vid):
        return self.env['shopify.variant.binding'].search(
            [('store_id', '=', self.store.id), ('shopify_id', '=', f'gid://shopify/ProductVariant/{vid}')]).product_id

    def import_order_node(self, node):
        self.fake.add_order(node)
        job = self.env['shopify.job'].enqueue(self.store, 'order', node['id'], payload=node, reference=node['name'])
        job.run()
        return job
