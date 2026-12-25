from odoo.tests import tagged

from ..lib.client import QboError
from ..models.qbo_connection import TOKENS
from .common import QboCase
from . import fake_qbo as F


@tagged('post_install', '-at_install')
class TestConnection(QboCase):

    def test_connecting_reads_company_preferences_and_lists(self):
        c = self.connection
        self.assertEqual(c.state, 'connected')
        self.assertEqual(c.realm_id, F.REALM)
        self.assertEqual(c.qbo_company_name, 'Northwind Supply Co.')
        self.assertEqual(c.qbo_country, 'US')
        self.assertTrue(c.is_us and c.automated_sales_tax)
        self.assertEqual(c.effective_tax_mode(), 'ast')
        self.assertEqual(c.home_currency_id, self.usd)
        self.assertTrue(c.last_reference_sync)
        self.assertEqual(self.env['qbo.account.map'].search_count([('connection_id', '=', c.id)]), 12)
        self.assertTrue(self.env['qbo.term.map'].search([('connection_id', '=', c.id)]).payment_term_id)
        self.assertEqual(self.env['qbo.tax.map'].by_qbo(c, 'NON').no_tax, True)
        self.assertIn(self.sale_tax, self.env['qbo.tax.map'].by_qbo(c, 'TAX').sale_tax_ids)
        token = self.env['qbo.token'].search([('connection_id', '=', c.id)])
        self.assertEqual(token.refresh_token, self.fake.refresh_token)
        self.assertTrue(c.refresh_expires_at)

    def test_receivable_and_payable_map_themselves(self):
        Map = self.env['qbo.account.map']
        Map.search([('connection_id', '=', self.connection.id)]).write({'account_id': False})
        Map.search([('connection_id', '=', self.connection.id)]).auto_map()
        self.assertEqual(Map.by_qbo(self.connection, self.fake.account_id('1200')).account_id, self.receivable)
        self.assertEqual(Map.by_qbo(self.connection, self.fake.account_id('2000')).account_id, self.payable)

    def test_expired_access_token_renews_and_saves_the_new_refresh_token(self):
        TOKENS.clear()
        token = self.env['qbo.token'].search([('connection_id', '=', self.connection.id)])
        token.access_expires_at = '2020-01-01 00:00:00'
        old = token.refresh_token
        self.connection.action_test()
        self.assertNotEqual(token.refresh_token, old)
        self.assertEqual(token.refresh_token, self.fake.refresh_token)

    def test_refused_refresh_marks_the_connection_expired(self):
        TOKENS.clear()
        self.fake.revoked = True
        token = self.env['qbo.token'].search([('connection_id', '=', self.connection.id)])
        token.access_expires_at = '2020-01-01 00:00:00'
        # no assertRaises here: it would roll the state back with its savepoint, while the real code commits it
        try:
            self.connection.action_test()
            raised = False
        except QboError:
            raised = True
        self.assertTrue(raised)
        self.assertEqual(self.connection.state, 'expired')

    def test_disconnect_revokes_and_forgets(self):
        self.connection.action_disconnect()
        self.assertTrue(self.fake.revoked)
        self.assertEqual(self.connection.state, 'disconnected')
        self.assertFalse(self.env['qbo.token'].search([('connection_id', '=', self.connection.id)]))

    def test_keys_are_needed_before_connecting(self):
        self.env['ir.config_parameter'].sudo().set_str('prisma_qbo.client_id', '')
        sandbox = self.env['qbo.connection'].create({'name': 'Other', 'environment': 'sandbox'})
        with self.assertRaises(Exception):
            sandbox.action_connect()

    def test_closed_books_and_open_date(self):
        self.connection.write({'books_closed_until': '2026-10-31', 'closed_books': 'stop'})
        self.assertIsNone(self.connection.open_date(self._date('2026-10-15')))
        self.connection.closed_books = 'move'
        self.assertEqual(str(self.connection.open_date(self._date('2026-10-15'))), '2026-11-01')
        self.assertEqual(str(self.connection.open_date(self._date('2026-11-15'))), '2026-11-15')

    def _date(self, text):
        from odoo import fields
        return fields.Date.to_date(text)

    def test_settings_show_the_chosen_company(self):
        settings = self.env['res.config.settings'].create({'qbo_connection_id': self.connection.id})
        self.assertEqual(settings.qbo_state, 'connected')
        self.assertEqual(settings.qbo_callback_address, 'http://odoo.test/qbo/connect/callback')
        settings.qbo_item_mode = 'account'
        settings.execute()
        self.assertEqual(self.connection.item_mode, 'account')
        labels = [f.string for name, f in settings._fields.items() if name.startswith('qbo_')]
        self.assertEqual(len(labels), len(set(labels)))

    def test_schedules_follow_settings(self):
        settings = self.env['res.config.settings'].create({'qbo_cron_changes': 7, 'qbo_cron_changes_active': True})
        settings.execute()
        self.assertEqual(self.env.ref('prisma_quickbooks_connector.cron_pull_changes').interval_number, 7)

    def test_setup_wizard_lists_what_is_left(self):
        wizard = self.env['qbo.setup.wizard'].create({'connection_id': self.connection.id})
        self.assertIn('Connected to QuickBooks', wizard.status_html)
        self.assertFalse(wizard.all_done)
        wizard.action_finish()
        self.assertTrue(self.connection.setup_done)

    def test_mapping_lists_keep_the_recordset_methods(self):
        # a field called "mapped" would hide recordset.mapped() on these models
        for model in ('qbo.account.map', 'qbo.tax.map', 'qbo.term.map', 'qbo.paymethod.map', 'qbo.dimension.map'):
            records = self.env[model].search([('connection_id', '=', self.connection.id)])
            self.assertEqual(records.mapped('id'), records.ids)
            self.assertIn('is_mapped', self.env[model]._fields)

    def test_keep_alive_renews_quiet_connections(self):
        token = self.env['qbo.token'].search([('connection_id', '=', self.connection.id)])
        token.refresh_rotated_at = '2020-01-01 00:00:00'
        before = self.fake.tokens_issued
        self.env['qbo.connection']._cron_keep_alive()
        self.assertEqual(self.fake.tokens_issued, before + 1)

    def test_read_calls_are_counted(self):
        self.connection.action_test()
        self.connection.invalidate_recordset(['read_calls_month'])
        self.assertGreater(self.connection.read_calls_month, 0)
