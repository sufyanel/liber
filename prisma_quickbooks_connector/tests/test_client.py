import json

from odoo.tests import tagged
from odoo.tests.common import BaseCase

from ..lib import client as C
from ..lib.countries import to_alpha2
from . import fake_qbo as F


@tagged('post_install', '-at_install')
class TestClient(BaseCase):
    """The API client alone, against the fake transport."""

    def setUp(self):
        super().setUp()
        self.fake = F.FakeQbo()
        self.sleeps = []
        answer = C.exchange_code('good-code', 'http://x/cb', F.CLIENT_ID, F.CLIENT_SECRET, transport=self.fake)
        self.token = answer['access_token']
        self.client = C.QboClient(F.REALM, lambda force=False: self.fake.access_token, transport=self.fake,
                                  sleep=self.sleeps.append, page_size=2)

    def test_authorize_url_carries_everything_intuit_needs(self):
        url = C.authorize_url('abc', 'https://odoo.example/qbo/connect/callback', 'state-1')
        self.assertTrue(url.startswith('https://appcenter.intuit.com/connect/oauth2?'))
        for part in ('client_id=abc', 'response_type=code', 'scope=com.intuit.quickbooks.accounting',
                     'state=state-1', 'redirect_uri=https%3A%2F%2Fodoo.example%2Fqbo%2Fconnect%2Fcallback'):
            self.assertIn(part, url)

    def test_bad_code_and_rotated_refresh(self):
        with self.assertRaises(C.QboError) as err:
            C.exchange_code('wrong', 'http://x/cb', F.CLIENT_ID, F.CLIENT_SECRET, transport=self.fake)
        self.assertEqual(err.exception.kind, 'auth')
        first = self.fake.refresh_token
        answer = C.refresh_tokens(first, F.CLIENT_ID, F.CLIENT_SECRET, transport=self.fake)
        self.assertNotEqual(answer['refresh_token'], first)
        with self.assertRaises(C.QboError):
            C.refresh_tokens(first, F.CLIENT_ID, F.CLIENT_SECRET, transport=self.fake)

    def test_query_pages_through_everything(self):
        for i in range(5):
            self.fake.add_customer(f'Customer {i}')
        rows = self.client.find('Customer')
        self.assertEqual(len(rows), 5)
        self.assertGreaterEqual(len(self.fake.calls_to('GET', '/query')), 3)

    def test_query_escapes_apostrophes(self):
        self.fake.add_customer("Adam's Candy Shop")
        rows = self.client.find('Customer', f"DisplayName = '{C.quote(chr(65) + 'dam' + chr(39) + 's Candy Shop')}'")
        self.assertEqual(len(rows), 1)

    def test_error_codes_become_kinds(self):
        self.fake.add_customer('Taken')
        with self.assertRaises(C.QboError) as err:
            self.client.create('Customer', {'DisplayName': 'Taken'})
        self.assertEqual((err.exception.kind, err.exception.code, err.exception.tid), ('duplicate_name', '6240',
                                                                                       'tid-123'))

    def test_throttle_and_server_errors_are_retried(self):
        self.fake.fail_next = [(429, '003001', 'ThrottleExceeded'), (503, '', 'Service unavailable')]
        info = self.client.company_info()
        self.assertEqual(info['CompanyName'], 'Northwind Supply Co.')
        self.assertEqual(len(self.sleeps), 2)

    def test_expired_access_token_is_renewed_once(self):
        forced = []
        client = C.QboClient(F.REALM, lambda force=False: forced.append(force) or (
            self.fake.access_token if force else 'old-token'), transport=self.fake)
        client.company_info()
        self.assertEqual(forced, [False, True])

    def test_minor_version_and_request_id_are_sent(self):
        self.client.create('Customer', {'DisplayName': 'With id'}, request_id='r' * 60)
        params = self.fake.calls[-1][2]
        self.assertEqual(params['minorversion'], 75)
        self.assertEqual(len(params['requestid']), 50)

    def test_cdc_returns_changes_and_deletions(self):
        customer = self.fake.add_customer('Changed')
        gone = self.fake.add_customer('Gone')
        self.fake.remove('Customer', gone['Id'])
        changes = self.client.cdc(['Customer'], '2000-01-01T00:00:00Z')
        ids = {(r['Id'], r.get('status')) for r in changes['Customer']}
        self.assertIn((customer['Id'], None), ids)
        self.assertIn((gone['Id'], 'Deleted'), ids)

    def test_batch_reports_each_item(self):
        self.fake.add_customer('Dup')
        results = self.client.batch([('create', 'Customer', {'DisplayName': 'New one'}),
                                     ('create', 'Customer', {'DisplayName': 'Dup'})])
        self.assertTrue(results[0][0]['Id'])
        self.assertEqual(results[1][1].kind, 'duplicate_name')

    def test_webhook_signature_and_both_formats(self):
        legacy = json.dumps({'eventNotifications': [{'realmId': F.REALM, 'dataChangeEvent': {'entities': [
            {'name': 'Invoice', 'id': '130', 'operation': 'Update', 'lastUpdated': '2026-11-02T10:00:00Z'}]}}]})
        self.assertTrue(C.verify_signature(legacy, F.sign(legacy), F.VERIFIER))
        self.assertFalse(C.verify_signature(legacy, F.sign(legacy + ' '), F.VERIFIER))
        self.assertFalse(C.verify_signature(legacy, None, F.VERIFIER))
        events = C.parse_webhook(legacy)
        self.assertEqual((events[0]['entity'], events[0]['id'], events[0]['operation']), ('invoice', '130', 'updated'))
        cloud = json.dumps([{'specversion': '1.0', 'id': 'evt-1', 'type': 'qbo.payment.void.v1',
                             'time': '2026-11-02T10:00:00Z', 'intuitentityid': '77', 'intuitaccountid': F.REALM}])
        events = C.parse_webhook(cloud)
        self.assertEqual((events[0]['entity'], events[0]['operation'], events[0]['event_id']), ('payment', 'void',
                                                                                                'evt-1'))

    def test_country_codes(self):
        self.assertEqual(to_alpha2('USA'), 'US')
        self.assertEqual(to_alpha2('GBR'), 'GB')
        self.assertEqual(to_alpha2('United States'), 'US')
        self.assertEqual(to_alpha2('ca'), 'CA')
        self.assertIsNone(to_alpha2(''))
