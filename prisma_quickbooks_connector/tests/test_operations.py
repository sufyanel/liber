from unittest.mock import patch

from odoo.exceptions import UserError
from odoo.tests import tagged

from ..lib.client import QboError
from ..models.qbo_job import JobError
from .common import QboCase

# Odoo Accounting (Enterprise) shows a settled invoice as 'in_payment' until the bank statement is matched;
# Community shows 'paid' at once.
PAID = ('paid', 'in_payment')


@tagged('post_install', '-at_install')
class TestItemTypes(QboCase):

    def test_category_and_product_choose_the_item_type(self):
        category = self.env['product.category'].create({'name': 'Labour', 'qbo_item_type': 'Service'})
        self.product.categ_id = category
        self.env['qbo.export'].ensure_item(self.connection, self.product)
        self.assertEqual(self.qbo('Item', self.product)['Type'], 'Service')
        other = self.product.copy({'default_code': 'RACK-9', 'categ_id': category.id})
        other.product_tmpl_id.qbo_item_type = 'NonInventory'
        self.env['qbo.export'].ensure_item(self.connection, other)
        self.assertEqual(self.qbo('Item', other)['Type'], 'NonInventory')

    def test_inventory_wanted_but_not_tracked_falls_back(self):
        self.product.product_tmpl_id.qbo_item_type = 'Inventory'
        self.env['qbo.export'].ensure_item(self.connection, self.product)
        self.assertEqual(self.qbo('Item', self.product)['Type'], 'NonInventory',
                         'not a stored product, and inventory tracking is off in QuickBooks')

    def test_inventory_item_takes_the_default_asset_account_and_the_sync_date(self):
        self.fake.prefs['ProductAndServicesPrefs']['QuantityOnHand'] = True
        self.connection.read_company()
        self.product.is_storable = True
        self.product.product_tmpl_id.qbo_item_type = 'Inventory'
        with self.assertRaisesRegex(JobError, 'not mapped'):
            self.env['qbo.export'].ensure_item(self.connection, self.product)
        asset = self.env['qbo.account.map'].by_qbo(self.connection, self.fake.account_id('1300'))
        self.connection.inventory_asset_account_id = asset
        self.env['qbo.export'].ensure_item(self.connection, self.product)
        row = self.qbo('Item', self.product)
        self.assertEqual((row['Type'], row['AssetAccountRef']['value']), ('Inventory', asset.qbo_id))
        self.assertEqual(row['InvStartDate'], '2026-01-01', 'bills dated from the start of the sync are accepted')

    def test_one_item_per_category_keeps_the_product_in_the_line(self):
        self.connection.item_mode = 'category'
        racks = self.env['product.category'].create({'name': 'Racking'})
        (self.product | self.service).categ_id = racks
        move = self.invoice()
        self.run_jobs()
        row = self.qbo('Invoice', move)
        items = {ln['SalesItemLineDetail']['ItemRef']['value'] for ln in row['Line']
                 if ln.get('DetailType') == 'SalesItemLineDetail'}
        self.assertEqual(len(items), 1)
        item = self.fake.get('Item', items.pop())
        self.assertEqual((item['Name'], item['Type']), ('Racking', 'Service'))
        self.assertIn('Pallet rack', row['Line'][0]['Description'])


@tagged('post_install', '-at_install')
class TestInvoiceOptions(QboCase):

    def test_online_payment_by_card_and_bank(self):
        self.connection.write({'online_card': True, 'online_bank': True})
        move = self.invoice()
        self.run_jobs()
        row = self.qbo('Invoice', move)
        self.assertTrue(row['AllowOnlineCreditCardPayment'])
        self.assertTrue(row['AllowOnlineACHPayment'])

    def test_location_follows_the_warehouse_of_the_order(self):
        self.fake.prefs['AccountingInfoPrefs']['TrackDepartments'] = True
        self.connection.read_company()
        self.connection.action_refresh_lists()
        east = self.env['qbo.dimension.map'].search([('connection_id', '=', self.connection.id),
                                                     ('kind', '=', 'location'), ('name', '=', 'East')])
        warehouse = self.env['stock.warehouse'].search([('company_id', '=', self.company.id)], limit=1)
        self.env['qbo.warehouse.map'].create({'connection_id': self.connection.id, 'warehouse_id': warehouse.id,
                                              'location_id': east.id})
        self.connection.location_source = 'warehouse'
        self.service.invoice_policy = 'order'
        order = self.env['sale.order'].create({'partner_id': self.partner.id, 'warehouse_id': warehouse.id,
                                               'order_line': [(0, 0, {'product_id': self.service.id,
                                                                      'product_uom_qty': 2})]})
        order.action_confirm()
        self.run_jobs()
        move = order._create_invoices()
        move.invoice_date = '2026-11-05'
        move.action_post()
        self.run_jobs()
        self.assertEqual(self.qbo('Invoice', move)['DepartmentRef']['value'], east.qbo_id)

    def test_warehouse_makes_its_location(self):
        self.fake.prefs['AccountingInfoPrefs']['TrackDepartments'] = True
        self.connection.read_company()
        warehouse = self.env['stock.warehouse'].search([('company_id', '=', self.company.id)], limit=1)
        row = self.env['qbo.warehouse.map'].create({'connection_id': self.connection.id,
                                                    'warehouse_id': warehouse.id})
        row.action_make_location()
        self.assertEqual(row.location_id.name, warehouse.name)
        self.assertTrue(self.fake.get('Department', row.location_id.qbo_id))

    def test_tax_exempt_customer(self):
        self.partner.write({'qbo_tax_exemption': '9', 'qbo_resale_number': 'NJ-RS-4417'})
        self.env['qbo.export'].ensure_partner(self.connection, self.partner, 'Customer')
        row = self.qbo('Customer', self.partner)
        self.assertEqual((row['Taxable'], row['TaxExemptionReasonId'], row['ResaleNum']), (False, 9, 'NJ-RS-4417'))
        other = self.env['res.partner'].create({'name': 'Taxed Inc', 'is_company': True, 'customer_rank': 1})
        self.env['qbo.export'].ensure_partner(self.connection, other, 'Customer')
        self.assertTrue(self.qbo('Customer', other)['Taxable'])

    def test_document_already_in_quickbooks_is_linked_not_made_twice(self):
        move = self.invoice(post=False)
        move.action_post()
        customer = self.env['qbo.export'].ensure_partner(self.connection, self.partner, 'Customer')
        typed = self.fake.add_invoice(customer, [(self.fake.add_item('Rack')['Id'], 1, 50.0, 'NON')], doc=move.name)
        self.run_jobs()
        self.assertEqual(self.binding(move, 'Invoice').qbo_id, typed['Id'])
        self.assertEqual(len([r for r in self.fake.all('Invoice') if r.get('DocNumber') == move.name]), 1)
        self.assertAlmostEqual(self.fake.get('Invoice', typed['Id'])['TotalAmt'], move.amount_total, 2)
        self.assertIn('already in QuickBooks', move.message_ids[:3].mapped('body')[0] + ''.join(
            move.message_ids.mapped('body')))

    def test_same_number_of_another_customer_is_not_linked(self):
        other = self.fake.add_customer('Someone Else')
        move = self.invoice(post=False)
        move.action_post()
        self.fake.add_invoice(other['Id'], [(self.fake.add_item('Rack')['Id'], 1, 50.0, 'NON')], doc=move.name)
        self.connection.duplicate_number = 'suffix'
        self.run_jobs()
        self.assertEqual(self.qbo('Invoice', move)['DocNumber'], f'{move.name}-1')

    def test_lookup_can_be_switched_off(self):
        self.connection.lookup_existing = False
        move = self.invoice()
        self.run_jobs()
        self.assertFalse([c for c in self.fake.calls if 'query' in c[1] and 'DocNumber' in str(c)])
        self.assertTrue(self.binding(move, 'Invoice'))

    def test_pay_link_sent_from_odoo(self):
        self.connection.fetch_pay_link = True
        move = self.invoice()
        self.run_jobs()
        action = move.action_qbo_send_pay_link()
        self.assertEqual(action['res_model'], 'mail.compose.message')
        template = self.env.ref('prisma_quickbooks_connector.mail_template_pay_link')
        body = template._render_field('body_html', move.ids)[move.id]
        self.assertIn(move.qbo_pay_link, body)
        plain = self.invoice()
        with self.assertRaisesRegex(UserError, 'no QuickBooks payment link'):
            plain.action_qbo_send_pay_link()


@tagged('post_install', '-at_install')
class TestUsSalesTax(QboCase):

    def setUp(self):
        super().setUp()
        self.connection.send_tax_amount = False
        self.fake.ast_rate = 0.0625

    def test_invoice_takes_the_tax_quickbooks_works_out(self):
        move = self.invoice([(self.product, 2, 310.0, None), (self.service, 1, 85.0, None)])
        self.run_jobs()
        self.assertTrue(move.qbo_us_tax)
        move.action_qbo_tax_from_qbo()
        product_line = move.invoice_line_ids.filtered(lambda ln: ln.product_id == self.product)
        service_line = move.invoice_line_ids.filtered(lambda ln: ln.product_id == self.service)
        self.assertEqual(product_line.tax_ids.amount, 6.25)
        self.assertFalse(service_line.tax_ids, 'the service has no sales tax, so QuickBooks did not tax it')
        self.assertAlmostEqual(move.amount_tax, 38.75, 2)
        self.assertEqual(move.state, 'posted')
        self.assertEqual(move.qbo_state, 'sent')
        self.assertAlmostEqual(self.qbo('Invoice', move)['TotalAmt'], move.amount_total, 2)
        self.assertFalse(self.env['qbo.job'].search([('res_id', '=', move.id), ('res_model', '=', 'account.move'),
                                                     ('state', '=', 'attention')]))

    def test_quotation_gets_the_tax_through_an_estimate(self):
        order = self.env['sale.order'].create({'partner_id': self.partner.id, 'order_line': [
            (0, 0, {'product_id': self.product.id, 'product_uom_qty': 1, 'price_unit': 400.0, 'tax_ids': [(5,)]})]})
        order.action_qbo_tax_from_qbo()
        self.assertEqual(order.order_line.tax_ids.amount, 6.25)
        self.assertAlmostEqual(order.amount_tax, 25.0, 2)
        self.assertTrue(self.binding(order, 'Estimate'))

    def test_paid_invoice_is_left_alone(self):
        move = self.invoice([(self.product, 1, 100.0, None)])
        self.run_jobs()
        self.pay(move)
        with self.assertRaisesRegex(UserError, 'paid'):
            move.action_qbo_tax_from_qbo()


@tagged('post_install', '-at_install')
class TestPaymentsFromQuickBooks(QboCase):

    def _qbo_payment(self, move, amount, account='1000'):
        row = self.qbo('Invoice', move)
        payment = self.fake.add_payment(row['CustomerRef']['value'], amount, [(row['Id'], 'Invoice', amount)],
                                        DepositToAccountRef={'value': self.fake.account_id(account)})
        self.env['qbo.cdc'].pull(self.connection)
        self.run_jobs()
        return self.env['qbo.binding'].record_of(self.connection, 'Payment', payment['Id'], 'account.payment')

    def test_small_difference_is_written_off(self):
        writeoff = self.env['account.account'].create({'name': 'Rounding QB', 'code': 'QBW1',
                                                       'account_type': 'expense',
                                                       'company_ids': [(6, 0, self.company.ids)]})
        self.connection.write({'writeoff_max': 0.05, 'writeoff_account_id': writeoff.id})
        move = self.invoice()
        self.run_jobs()
        self._qbo_payment(move, round(move.amount_total - 0.03, 2))
        self.assertIn(move.payment_state, PAID)
        lines = self.env['account.move.line'].search([('account_id', '=', writeoff.id)])
        self.assertAlmostEqual(sum(lines.mapped('debit')), 0.03, 2)

    def test_larger_difference_stays_open(self):
        writeoff = self.env['account.account'].search([('account_type', '=', 'expense'),
                                                       ('company_ids', 'in', self.company.id)], limit=1)
        self.connection.write({'writeoff_max': 0.05, 'writeoff_account_id': writeoff.id})
        move = self.invoice()
        self.run_jobs()
        self._qbo_payment(move, round(move.amount_total - 5.0, 2))
        self.assertEqual(move.payment_state, 'partial')
        self.assertAlmostEqual(move.amount_residual, 5.0, 2)

    def test_unmapped_account_uses_the_chosen_journal(self):
        cash = self.env['account.journal'].create({'name': 'Card takings', 'type': 'bank', 'code': 'QBCT',
                                                   'company_id': self.company.id})
        self.connection.payment_journal_id = cash
        move = self.invoice()
        self.run_jobs()
        payment = self._qbo_payment(move, move.amount_total, account='1499')
        self.assertEqual(payment.journal_id, cash)


@tagged('post_install', '-at_install')
class TestWatching(QboCase):

    def test_totals_check_finds_a_change_made_in_quickbooks_and_clears_it(self):
        move = self.invoice()
        self.run_jobs()
        row = self.qbo('Invoice', move)
        self.fake.touch('Invoice', row['Id'], TotalAmt=row['TotalAmt'] + 12.5)
        self.assertEqual(self.env['qbo.mismatch'].check_totals(self.connection), 1)
        self.assertEqual(move.qbo_state, 'mismatch')
        flagged = self.env['qbo.mismatch'].search([('move_id', '=', move.id), ('state', '=', 'open')])
        self.assertAlmostEqual(flagged.difference, -12.5, 2)
        self.assertTrue([c for c in self.fake.calls if 'IN (' in str(c)], 'one query for many documents')
        self.fake.touch('Invoice', row['Id'], TotalAmt=move.amount_total)
        self.assertEqual(self.env['qbo.mismatch'].check_totals(self.connection), 0)
        self.assertEqual(move.qbo_state, 'sent')
        self.connection.totals_check_days = 0
        self.assertEqual(self.env['qbo.mismatch'].check_totals(self.connection), 0)

    def test_sending_pauses_and_starts_again(self):
        self.connection.pause_after = 1
        Map = self.env['qbo.account.map']
        Map.by_qbo(self.connection, self.fake.account_id('4000')).account_id = False
        stuck = self.invoice()
        self.run_jobs()
        self.assertEqual(self.env['qbo.job'].search([('res_id', '=', stuck.id)]).state, 'attention')
        waiting = self.invoice()
        self.env['qbo.job']._cron_process()
        self.assertTrue(self.connection.sending_paused)
        job = self.env['qbo.job'].search([('res_model', '=', 'account.move'), ('res_id', '=', waiting.id)])
        self.assertEqual(job.state, 'pending', 'held while paused')
        self.assertIn('paused', ' '.join(self.connection.message_ids.mapped('body')))
        run = self.env['qbo.schedule.run'].search([('schedule', '=', 'queue')])
        self.assertEqual(run.status, 'paused')
        self.env['qbo.job'].search([('res_id', '=', stuck.id)]).action_ignore(reason='Sent by hand')
        Map.by_qbo(self.connection, self.fake.account_id('4000')).account_id = self.income
        self.env['qbo.job']._cron_process()
        self.assertFalse(self.connection.sending_paused)
        self.assertEqual(job.state, 'done')

    def test_email_at_once(self):
        self.connection.write({'alert_mode': 'all', 'alert_emails': 'books@acme.example, cfo@acme.example'})
        Map = self.env['qbo.account.map']
        Map.by_qbo(self.connection, self.fake.account_id('4000')).account_id = False
        self.invoice()
        self.run_jobs()
        mail = self.env['mail.mail'].search([('subject', 'like', 'QuickBooks:%needs attention')])
        self.assertTrue(mail)
        self.assertIn('cfo@acme.example', mail[:1].email_to)
        self.connection.alert_mode = 'critical'
        before = self.env['mail.mail'].search_count([])
        self.invoice()
        self.run_jobs()
        self.assertEqual(self.env['mail.mail'].search_count([]), before, 'critical only: no mail per document')

    def test_connection_lost_sends_the_critical_email(self):
        self.connection.write({'alert_mode': 'critical', 'alert_emails': 'it@acme.example'})
        self.fake.revoked = True
        # no assertRaises: its savepoint would undo what the real code commits
        try:
            self.connection._refresh_access(force=True)
            raised = False
        except QboError:
            raised = True
        self.assertTrue(raised)
        self.assertEqual(self.connection.state, 'expired')
        self.assertTrue(self.env['mail.mail'].search([('subject', '=', 'QuickBooks connection lost')]))

    def test_ignore_with_a_reason(self):
        Map = self.env['qbo.account.map']
        Map.by_qbo(self.connection, self.fake.account_id('4000')).account_id = False
        self.invoice()
        job = self.run_jobs()
        action = job.action_ignore_with_reason()
        wizard = self.env[action['res_model']].with_context(action['context']).create({'reason': 'Entered by hand'})
        wizard.action_confirm()
        self.assertEqual((job.state, job.ignore_reason), ('cancel', 'Entered by hand'))

    def test_schedule_health_notes_success_and_failure(self):
        self.env['qbo.job']._cron_process()
        run = self.env['qbo.schedule.run'].search([('schedule', '=', 'queue')])
        self.assertEqual(run.status, 'ok')
        self.assertTrue(run.last_success)
        # a plain try: assertRaises would roll the note back with its savepoint
        raised = False
        with patch.object(type(self.env['qbo.mismatch']), 'check', side_effect=ValueError('database busy')):
            try:
                self.env['qbo.mismatch']._cron_check()
            except ValueError:
                raised = True
        self.assertTrue(raised)
        failed = self.env['qbo.schedule.run'].search([('schedule', '=', 'balances')])
        self.assertEqual((failed.status, failed.fail_count), ('failed', 1))
        self.assertIn('database busy', failed.last_error)
