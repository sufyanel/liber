from odoo.tests import tagged
from odoo.tests.common import BaseCase

from odoo.addons.prisma_shopify_connector.lib.client import ShopifyClient, ShopifyError, gid_to_id, make_gid, normalize_domain

from .fake_shopify import FakeShopify


@tagged('post_install', '-at_install')
class TestClient(BaseCase):

    def make(self, fake, **kw):
        sleeps = []
        kw.setdefault('access_token', 'shpat_test')
        client = ShopifyClient('prisma-test', transport=fake, sleep=sleeps.append, **kw)
        return client, sleeps

    def test_domain_and_ids(self):
        self.assertEqual(normalize_domain('https://My-Shop.myshopify.com/admin'), 'my-shop.myshopify.com')
        self.assertEqual(normalize_domain('my-shop'), 'my-shop.myshopify.com')
        self.assertEqual(gid_to_id('gid://shopify/Order/123'), '123')
        self.assertEqual(make_gid('Order', 5), 'gid://shopify/Order/5')
        self.assertEqual(make_gid('Order', 'gid://shopify/Order/5'), 'gid://shopify/Order/5')

    def test_url_and_version(self):
        fake = FakeShopify()
        seen = []
        orig = fake.post

        def spy(url, headers, body, timeout):
            seen.append(url)
            return orig(url, headers, body, timeout)

        fake.post = spy
        client, _sleeps = self.make(fake)
        client.execute('query ShopInfo { shop { name } }')
        self.assertEqual(seen[0], 'https://prisma-test.myshopify.com/admin/api/2026-10/graphql.json')

    def test_throttle_waits_and_retries(self):
        fake = FakeShopify()
        fake.throttle_next = 2
        client, sleeps = self.make(fake)
        data = client.execute('query ShopInfo { shop { name } }')
        self.assertEqual(data['shop']['name'], 'Prisma Test Shop')
        self.assertEqual(len(fake.ops('ShopInfo')), 3)
        self.assertTrue(sleeps and all(s > 0 for s in sleeps))

    def test_server_errors_retry_then_give_up(self):
        fake = FakeShopify()
        fake.fail_next = [503, 429]
        client, sleeps = self.make(fake)
        client.execute('query ShopInfo { shop { name } }')
        self.assertEqual(len(sleeps), 2)
        fake.fail_next = [503] * 10
        with self.assertRaises(ShopifyError) as err:
            client.execute('query ShopInfo { shop { name } }')
        self.assertTrue(err.exception.retryable)

    def test_bad_token(self):
        client, _sleeps = self.make(FakeShopify(), access_token='wrong')
        with self.assertRaises(ShopifyError) as err:
            client.execute('query ShopInfo { shop { name } }')
        self.assertEqual(err.exception.kind, 'auth')

    def test_client_credentials_token_reuse_and_refresh(self):
        fake = FakeShopify()
        store = {}
        clock = [1000.0]
        client, _sleeps = self.make(
            fake, auth_type='client_credentials', access_token=None, client_id='cid', client_secret='secret_ok',
            token_getter=lambda: (store.get('t'), store.get('e')),
            token_setter=lambda t, e: store.update(t=t, e=e), clock=lambda: clock[0])
        client.execute('query ShopInfo { shop { name } }')
        client.execute('query ShopInfo { shop { name } }')
        self.assertEqual(fake.token_requests, 1, 'a valid token is reused')
        clock[0] += 86400  # a day later the token is near expiry
        client.execute('query ShopInfo { shop { name } }')
        self.assertEqual(fake.token_requests, 2)
        # Shopify revoked the token early: one 401, a new token, success
        fake.valid_tokens.discard(store['t'])
        client.execute('query ShopInfo { shop { name } }')
        self.assertEqual(fake.token_requests, 3)

    def test_client_credentials_bad_secret(self):
        client, _sleeps = self.make(FakeShopify(), auth_type='client_credentials', access_token=None,
                                    client_id='cid', client_secret='nope')
        with self.assertRaises(ShopifyError) as err:
            client.execute('query ShopInfo { shop { name } }')
        self.assertEqual(err.exception.kind, 'auth')

    def test_pagination(self):
        fake = FakeShopify()
        fake.locations = [{'id': f'gid://shopify/Location/{i}', 'name': f'L{i}', 'isActive': True} for i in range(5)]
        client, _sleeps = self.make(fake)
        from odoo.addons.prisma_shopify_connector.lib import queries as Q
        names = [n['name'] for n in client.paginate(Q.LOCATIONS, {}, ['locations'])]
        self.assertEqual(names, ['L0', 'L1', 'L2', 'L3', 'L4'])
        self.assertEqual(len(fake.ops('Locations')), 3)
