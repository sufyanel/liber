import json
from unittest.mock import patch
from urllib.parse import parse_qs, urlparse

from odoo.tests import HttpCase, tagged
from odoo.tools import mute_logger

from ..lib.client import exchange_code
from .common import QUIET
from . import fake_qbo as F


@tagged('post_install', '-at_install')
class TestControllers(HttpCase):

    def setUp(self):
        super().setUp()
        self.enterContext(mute_logger(*QUIET))
        Param = self.env['ir.config_parameter'].sudo()
        Param.set_str('prisma_qbo.client_id', F.CLIENT_ID)
        Param.set_str('prisma_qbo.client_secret', F.CLIENT_SECRET)
        Param.set_str('prisma_qbo.verifier_token', F.VERIFIER)
        Param.set_str('prisma_qbo.test_base_url', self.base_url())
        self.fake = F.FakeQbo()
        Connection = type(self.env['qbo.connection'])
        for name, value in (('_client_transport', lambda s: self.fake), ('_client_sleep', lambda s: (lambda x: None))):
            p = patch.object(Connection, name, value)
            p.start()
            self.addCleanup(p.stop)
        self.connection = self.env['qbo.connection'].create({'name': 'Hooked'})

    def _connect(self):
        answer = exchange_code('good-code', 'x', F.CLIENT_ID, F.CLIENT_SECRET, transport=self.fake)
        self.connection.finish_connection(answer, F.REALM)

    def _post(self, body, signature=None):
        return self.url_open('/qbo/webhook', data=body, headers={
            'intuit-signature': signature if signature is not None else F.sign(body),
            'Content-Type': 'application/json'})

    def test_webhook_queues_a_read_and_drops_copies(self):
        self._connect()
        body = json.dumps({'eventNotifications': [{'realmId': F.REALM, 'dataChangeEvent': {'entities': [
            {'name': 'Customer', 'id': '501', 'operation': 'Create', 'lastUpdated': '2026-11-02T10:00:00Z'}]}}]})
        self.assertEqual(self._post(body).status_code, 200)
        self.assertEqual(self._post(body).status_code, 200)
        jobs = self.env['qbo.job'].search([('connection_id', '=', self.connection.id), ('kind', '=', 'pull')])
        self.assertEqual(len(jobs), 1)
        self.assertEqual((jobs.qbo_type, jobs.qbo_id, jobs.operation, jobs.topic), ('Customer', '501', 'created',
                                                                                    'webhook'))

    def test_cloud_events_format(self):
        self._connect()
        body = json.dumps([{'specversion': '1.0', 'id': 'evt-9', 'type': 'qbo.invoice.deleted.v1',
                            'time': '2026-11-02T10:00:00Z', 'intuitentityid': '88', 'intuitaccountid': F.REALM}])
        self._post(body)
        job = self.env['qbo.job'].search([('connection_id', '=', self.connection.id), ('qbo_id', '=', '88')])
        self.assertEqual((job.qbo_type, job.operation), ('Invoice', 'deleted'))

    def test_webhook_with_a_wrong_signature_is_refused(self):
        self._connect()
        body = json.dumps({'eventNotifications': []})
        self.assertEqual(self._post(body, signature='bad').status_code, 401)

    def test_connect_goes_to_intuit_and_comes_back_connected(self):
        self.authenticate('admin', 'admin')
        response = self.url_open(f'/qbo/connect/start?connection={self.connection.id}', allow_redirects=False)
        self.assertEqual(response.status_code, 303)
        target = urlparse(response.headers['Location'])
        self.assertEqual(target.netloc, 'appcenter.intuit.com')
        query = parse_qs(target.query)
        self.assertEqual(query['client_id'], [F.CLIENT_ID])
        state = query['state'][0]
        back = self.url_open(f'/qbo/connect/callback?code=good-code&realmId={F.REALM}&state={state}',
                             allow_redirects=False)
        self.assertEqual(back.status_code, 303)
        self.assertIn(f'action_qbo_connection/{self.connection.id}', back.headers['Location'])
        self.assertEqual(self.connection.state, 'connected')
        self.assertEqual(self.connection.qbo_company_name, 'Northwind Supply Co.')
        again = self.url_open(f'/qbo/connect/callback?code=good-code&realmId={F.REALM}&state={state}')
        self.assertIn('expired', again.text)

    def test_refused_access_shows_a_page(self):
        self.authenticate('admin', 'admin')
        response = self.url_open(f'/qbo/connect/start?connection={self.connection.id}', allow_redirects=False)
        state = parse_qs(urlparse(response.headers['Location']).query)['state'][0]
        page = self.url_open(f'/qbo/connect/callback?error=access_denied&state={state}')
        self.assertIn('You did not allow the access', page.text)
        self.assertEqual(self.connection.state, 'draft')

    def test_disconnect_url_checks_with_intuit(self):
        self._connect()
        self.url_open(f'/qbo/disconnect?realmId={F.REALM}')
        self.assertEqual(self.connection.state, 'connected')
        self.fake.revoked = True
        self.url_open(f'/qbo/disconnect?realmId={F.REALM}')
        self.assertEqual(self.connection.state, 'disconnected')
