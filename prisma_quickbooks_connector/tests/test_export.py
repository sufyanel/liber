from odoo.tests import tagged

from .common import QboCase


@tagged('post_install', '-at_install')
class TestExportContacts(QboCase):

    def test_customer_made_with_its_details(self):
        self.env['qbo.export'].ensure_partner(self.connection, self.partner, 'Customer')
        row = self.qbo('Customer', self.partner)
        self.assertEqual(row['DisplayName'], 'Acme Corp')
        self.assertEqual(row['PrimaryEmailAddr']['Address'], 'ap@acme.example')
        self.assertEqual(row['BillAddr']['City'], 'Newark')
        self.assertEqual(row['BillAddr']['Country'], 'US')

    def test_existing_customer_found_by_email_is_linked_not_copied(self):
        existing = self.fake.add_customer('ACME Corporation', email='ap@acme.example')
        qbo_id = self.env['qbo.export'].ensure_partner(self.connection, self.partner, 'Customer')
        self.assertEqual(qbo_id, existing['Id'])
        self.assertEqual(len(self.fake.all('Customer')), 1)
        self.assertEqual(self.binding(self.partner, 'Customer').origin, 'qbo')

    def test_name_taken_by_a_vendor_gets_the_suffix(self):
        self.fake.add_vendor('Acme Corp')
        self.connection.partner_match = 'email'
        self.env['qbo.export'].ensure_partner(self.connection, self.partner, 'Customer')
        self.assertEqual(self.qbo('Customer', self.partner)['DisplayName'], 'Acme Corp (C)')

    def test_vendor_carries_tax_id(self):
        self.env['qbo.export'].ensure_partner(self.connection, self.vendor, 'Vendor')
        self.assertEqual(self.qbo('Vendor', self.vendor)['TaxIdentifier'], '12-3456789')

    def test_changed_contact_is_sent_again_with_sync_token(self):
        self.env['qbo.export'].ensure_partner(self.connection, self.partner, 'Customer')
        self.partner.write({'phone': '+1 555 201 8890'})
        jobs = self.run_jobs()
        self.assertEqual(jobs.mapped('state'), ['done'])
        row = self.qbo('Customer', self.partner)
        self.assertEqual(row['PrimaryPhone']['FreeFormNumber'], '+1 555 201 8890')
        self.assertEqual(row['SyncToken'], '1')

    def test_unchanged_contact_is_not_sent(self):
        self.env['qbo.export'].ensure_partner(self.connection, self.partner, 'Customer')
        calls = len(self.fake.calls)
        self.env['qbo.export']._send_partner(self.connection, self.partner, 'Customer')
        self.assertEqual(len(self.fake.calls), calls)

    def test_stale_sync_token_is_read_again(self):
        self.env['qbo.export'].ensure_partner(self.connection, self.partner, 'Customer')
        row = self.qbo('Customer', self.partner)
        self.fake.touch('Customer', row['Id'], Notes='edited in QuickBooks')
        self.partner.write({'phone': '123'})
        jobs = self.run_jobs()
        self.assertEqual(jobs.mapped('state'), ['done'])

    def test_conflict_policy_stop_and_ask(self):
        self.connection.conflict_policy = 'flag'
        self.env['qbo.export'].ensure_partner(self.connection, self.partner, 'Customer')
        self.fake.touch('Customer', self.qbo('Customer', self.partner)['Id'], Notes='edited')
        self.partner.write({'phone': '999'})
        job = self.run_jobs()
        self.assertEqual((job.state, job.error_kind), ('attention', 'conflict'))
        job.action_keep_odoo()
        self.assertEqual(job.state, 'done')
        self.assertEqual(self.qbo('Customer', self.partner)['PrimaryPhone']['FreeFormNumber'], '999')

    def test_conflict_policy_quickbooks_wins(self):
        self.connection.conflict_policy = 'qbo'
        self.env['qbo.export'].ensure_partner(self.connection, self.partner, 'Customer')
        self.fake.touch('Customer', self.qbo('Customer', self.partner)['Id'],
                        PrimaryEmailAddr={'Address': 'new@acme.example'})
        self.partner.write({'phone': '777'})
        self.run_jobs()
        self.assertEqual(self.partner.email, 'new@acme.example')

    def test_foreign_currency_gets_its_own_customer(self):
        self.fake.prefs['CurrencyPrefs']['MultiCurrencyEnabled'] = True
        self.connection.read_company()
        eur_id = self.env['qbo.export'].ensure_partner(self.connection, self.partner, 'Customer', 'EUR')
        row = self.fake.get('Customer', eur_id)
        self.assertEqual(row['CurrencyRef']['value'], 'EUR')
        self.assertEqual(row['DisplayName'], 'Acme Corp (EUR)')

    def test_extra_field_mapping(self):
        field = self.env['ir.model.fields']._get('res.partner', 'ref')
        self.env['qbo.field.map'].create({'connection_id': self.connection.id, 'object': 'customer',
                                          'field_id': field.id, 'qbo_path': 'AcctNum', 'direction': 'to_qbo'})
        self.partner.ref = 'C-0042'
        self.env['qbo.export'].ensure_partner(self.connection, self.partner, 'Customer')
        self.assertEqual(self.qbo('Customer', self.partner)['AcctNum'], 'C-0042')


@tagged('post_install', '-at_install')
class TestExportItems(QboCase):

    def test_item_per_product(self):
        self.env['qbo.export'].ensure_item(self.connection, self.product)
        row = self.qbo('Item', self.product)
        self.assertEqual(row['Name'], '[RACK-8] Pallet rack')
        self.assertEqual(row['Sku'], 'RACK-8')
        self.assertEqual(row['Type'], 'NonInventory')
        self.assertEqual(row['IncomeAccountRef']['value'], self.fake.account_id('4000'))
        self.assertTrue(row['Taxable'])

    def test_existing_item_found_by_sku(self):
        item = self.fake.add_item('Rack eight foot', sku='RACK-8')
        self.assertEqual(self.env['qbo.export'].ensure_item(self.connection, self.product), item['Id'])

    def test_item_per_income_account(self):
        self.connection.item_mode = 'account'
        first = self.env['qbo.export'].ensure_item(self.connection, self.product)
        second = self.env['qbo.export'].ensure_item(self.connection, self.service)
        self.assertEqual(first, second)
        self.assertEqual(len(self.fake.all('Item')), 1)

    def test_single_item(self):
        self.connection.write({'item_mode': 'single', 'single_item_name': 'Odoo sales'})
        qbo_id = self.env['qbo.export'].ensure_item(self.connection, self.product)
        self.assertEqual(self.fake.get('Item', qbo_id)['Name'], 'Odoo sales')

    def test_inventory_item_needs_start_date_and_quantity(self):
        self.fake.prefs['ProductAndServicesPrefs']['QuantityOnHand'] = True
        self.connection.read_company()
        self.connection.storable_as = 'inventory'
        self.product.is_storable = True
        valuation = self.product.product_tmpl_id.get_product_accounts().get('stock_valuation')
        self.env['qbo.account.map'].by_qbo(self.connection, self.fake.account_id('1300')).account_id = valuation
        self.env['qbo.export'].ensure_item(self.connection, self.product)
        row = self.qbo('Item', self.product)
        self.assertEqual(row['Type'], 'Inventory')
        self.assertTrue(row['TrackQtyOnHand'])
        self.assertIn('InvStartDate', row)

    def test_several_odoo_accounts_on_one_quickbooks_account(self):
        freight = self.env['account.account'].create({'name': 'Freight income', 'code': 'QBF1', 'account_type': 'income',
                                                      'company_ids': [(6, 0, self.company.ids)]})
        sales = self.env['qbo.account.map'].by_qbo(self.connection, self.fake.account_id('4000'))
        sales.extra_account_ids = freight
        self.assertEqual(self.env['qbo.account.map'].for_account(self.connection, freight), sales.qbo_id)

    def test_unmapped_income_account_waits_with_a_clear_message(self):
        self.env['qbo.account.map'].by_qbo(self.connection, self.fake.account_id('4000')).account_id = False
        self.env['qbo.job'].enqueue(self.connection, 'item', self.product)
        job = self.run_jobs()
        self.assertEqual(job.error_kind, 'not_mapped')
        self.assertIn('not mapped', job.message)


@tagged('post_install', '-at_install')
class TestExportInvoices(QboCase):

    def test_posted_invoice_is_queued_and_sent(self):
        move = self.invoice()
        self.assertEqual(move.qbo_state, 'queued')
        job = self.run_jobs()
        self.assertEqual(job.state, 'done', job.message)
        row = self.qbo('Invoice', move)
        self.assertEqual(row['DocNumber'], move.name)
        self.assertEqual(row['TxnDate'], '2026-11-02')
        lines = [ln for ln in row['Line'] if ln['DetailType'] == 'SalesItemLineDetail']
        self.assertEqual([ln['SalesItemLineDetail']['TaxCodeRef']['value'] for ln in lines], ['TAX', 'NON'])
        self.assertEqual(row['TxnTaxDetail']['TotalTax'], round(move.amount_tax, 2))
        self.assertAlmostEqual(row['TotalAmt'], move.amount_total)
        self.assertEqual(move.qbo_state, 'sent')
        self.assertIn('Invoice', move.qbo_ref)

    def test_quickbooks_works_out_its_own_tax_when_asked(self):
        self.connection.send_tax_amount = False
        self.fake.ast_rate = 0.0625
        move = self.invoice()
        job = self.run_jobs()
        self.assertEqual((job.state, job.error_kind), ('attention', 'total_mismatch'))
        self.assertEqual(move.qbo_state, 'mismatch')
        self.connection.total_tolerance = 50
        self.assertTrue(self.qbo('Invoice', move))

    def test_documents_before_the_start_date_are_left(self):
        move = self.invoice(date='2025-12-15')
        self.assertFalse(self.env['qbo.job'].search([('res_id', '=', move.id), ('res_model', '=', 'account.move')]))
        move.action_qbo_send()
        self.assertTrue(self.qbo('Invoice', move))

    def test_manual_trigger_waits_for_the_button(self):
        self.connection.export_trigger = 'manual'
        move = self.invoice()
        self.assertEqual(move.qbo_state, 'none')

    def test_discount_as_net_price_and_as_a_line(self):
        move = self.invoice(lines=[(self.service, 3, 100.0, None)], post=False)
        move.invoice_line_ids.discount = 10
        move.action_post()
        self.run_jobs()
        line = self.qbo('Invoice', move)['Line'][0]
        self.assertEqual(line['Amount'], 270.0)
        self.connection.discount_mode = 'line'
        other = self.invoice(lines=[(self.service, 3, 100.0, None)], post=False)
        other.invoice_line_ids.discount = 10
        other.action_post()
        self.run_jobs()
        row = self.qbo('Invoice', other)
        self.assertEqual(row['Line'][0]['Amount'], 300.0)
        self.assertEqual(row['Line'][-1]['DetailType'], 'DiscountLineDetail')
        self.assertEqual(row['TotalAmt'], 270.0)

    def test_used_number_moves_to_the_memo(self):
        customer = self.fake.add_customer('Someone else')
        move = self.invoice(post=False)
        move.action_post()
        self.fake.add_invoice(customer['Id'], [], doc=move.name)
        job = self.run_jobs()
        self.assertEqual(job.state, 'done', job.message)
        row = self.qbo('Invoice', move)
        self.assertNotIn('DocNumber', row)
        self.assertIn(move.name, row['PrivateNote'])

    def test_used_number_gets_a_suffix(self):
        self.connection.duplicate_number = 'suffix'
        customer = self.fake.add_customer('Someone else')
        move = self.invoice(post=False)
        move.action_post()
        self.fake.add_invoice(customer['Id'], [], doc=move.name)
        self.run_jobs()
        self.assertTrue(self.qbo('Invoice', move)['DocNumber'].endswith('-1'))

    def test_closed_books_stop_or_move(self):
        self.fake.prefs['AccountingInfoPrefs']['BookCloseDate'] = '2026-11-30'
        self.connection.read_company()
        move = self.invoice()
        job = self.run_jobs()
        self.assertEqual(job.error_kind, 'closed_period')
        self.connection.closed_books = 'move'
        job.action_retry()
        self.assertEqual(job.state, 'done')
        self.assertEqual(self.qbo('Invoice', move)['TxnDate'], '2026-12-01')

    def test_credit_note_becomes_credit_memo(self):
        move = self.invoice(move_type='out_refund', lines=[(self.service, 1, 85.0, None)])
        self.run_jobs()
        self.assertEqual(self.qbo('CreditMemo', move)['TotalAmt'], 85.0)

    def test_reposted_invoice_updates_quickbooks(self):
        move = self.invoice()
        self.run_jobs()
        move.button_draft()
        move.invoice_line_ids[1].quantity = 5
        move.action_post()
        self.run_jobs()
        row = self.qbo('Invoice', move)
        self.assertAlmostEqual(row['TotalAmt'], move.amount_total)
        self.assertEqual(row['SyncToken'], '1')
        self.assertEqual(len(self.fake.all('Invoice')), 1)

    def test_cancelled_invoice_is_voided(self):
        move = self.invoice()
        self.run_jobs()
        move.button_draft()
        move.button_cancel()
        job = self.run_jobs()
        self.assertIn('voided', job.note)
        self.assertEqual(self.qbo('Invoice', move)['TotalAmt'], 0)

    def test_payment_link_and_email(self):
        self.connection.write({'fetch_pay_link': True, 'send_email': True})
        move = self.invoice()
        self.run_jobs()
        self.assertTrue(move.qbo_pay_link.startswith('https://connect.intuit.example/pay/'))
        self.assertEqual(self.fake.sent_emails[0][2], 'ap@acme.example')

    def test_class_and_location_from_analytics(self):
        self.fake.prefs['AccountingInfoPrefs'].update(ClassTrackingPerTxnLine=True, TrackDepartments=True)
        plan = self.env['account.analytic.plan'].create({'name': 'Departments'})
        regions = self.env['account.analytic.plan'].create({'name': 'Regions'})
        self.connection.write({'class_plan_id': plan.id, 'location_plan_id': regions.id})
        self.connection.action_refresh_lists()
        projects = self.env['account.analytic.account'].search([('name', '=', 'Projects')])
        east = self.env['account.analytic.account'].search([('name', '=', 'East')])
        move = self.invoice(post=False)
        move.invoice_line_ids.analytic_distribution = {str(projects.id): 50, str(east.id): 50}
        move.action_post()
        self.run_jobs()
        row = self.qbo('Invoice', move)
        self.assertTrue(row['Line'][0]['SalesItemLineDetail']['ClassRef']['value'])
        self.assertTrue(row['DepartmentRef']['value'])

    def test_bill_lines_by_account_with_us_tax_line(self):
        move = self.bill(amount=1000.0)
        self.run_jobs()
        row = self.qbo('Bill', move)
        self.assertEqual(row['DocNumber'], 'INV-5521')
        detail = row['Line'][0]['AccountBasedExpenseLineDetail']
        self.assertEqual(detail['AccountRef']['value'], self.fake.account_id('6000'))
        self.assertEqual(row['TotalAmt'], 1000.0)
        self.assertEqual(self.qbo('Vendor', self.vendor)['DisplayName'], 'Pacific Steel')

    def test_journals_left_out(self):
        other = self.sale_journal.copy({'name': 'Other sales', 'code': 'OSJ'})
        self.connection.sale_journal_ids = other
        move = self.invoice()
        self.assertEqual(move.qbo_state, 'none')

    def test_send_existing_documents(self):
        self.connection.export_trigger = 'manual'
        old = self.invoice(date='2025-06-01')
        wizard = self.env['qbo.send.wizard'].create({'connection_id': self.connection.id, 'date_from': '2025-01-01',
                                                     'date_to': '2026-12-31'})
        wizard.action_send()
        self.run_jobs()
        self.assertTrue(self.qbo('Invoice', old))

    def test_safety_net_finds_unsent_documents(self):
        move = self.invoice()
        self.env['qbo.job'].search([]).unlink()
        self.env['qbo.export']._cron_send()
        self.run_jobs()
        self.assertTrue(self.qbo('Invoice', move))


@tagged('post_install', '-at_install')
class TestExportPayments(QboCase):

    def test_payment_applied_to_its_invoice(self):
        move = self.invoice()
        self.run_jobs()
        payment = self.pay(move)
        job = self.run_jobs()
        self.assertEqual(job.state, 'done', job.message)
        row = self.qbo('Payment', payment)
        self.assertEqual(row['TotalAmt'], round(move.amount_total, 2))
        self.assertEqual(row['Line'][0]['LinkedTxn'][0]['TxnId'], self.binding(move, 'Invoice').qbo_id)
        self.assertEqual(row['DepositToAccountRef']['value'], self.fake.account_id('1000'))
        self.assertEqual(self.qbo('Invoice', move)['Balance'], 0)

    def test_partial_payment(self):
        move = self.invoice()
        self.run_jobs()
        self.pay(move, amount=200.0)
        self.run_jobs()
        self.assertAlmostEqual(self.qbo('Invoice', move)['Balance'], round(move.amount_total - 200.0, 2))

    def test_payment_waits_for_its_invoice(self):
        self.connection.export_trigger = 'manual'
        move = self.invoice()
        payment = self.pay(move)
        self.connection.export_trigger = 'auto'
        job = self.env['qbo.export'].queue_record(self.connection, payment)
        job.run()
        self.assertEqual(job.error_kind, 'linked_missing')
        self.run_jobs()
        job.action_retry()
        self.assertEqual(job.state, 'done')
        self.assertTrue(self.qbo('Payment', payment))

    def test_unmapped_bank_uses_the_fallback_account(self):
        self.env['qbo.account.map'].by_qbo(self.connection, self.fake.account_id('1000')).account_id = False
        move = self.invoice()
        self.run_jobs()
        payment = self.pay(move)
        job = self.run_jobs()
        self.assertEqual(job.error_kind, 'not_mapped')
        self.connection.payment_account_id = self.env['qbo.account.map'].by_qbo(self.connection,
                                                                                self.fake.account_id('1499'))
        job.action_retry()
        self.assertEqual(self.qbo('Payment', payment)['DepositToAccountRef']['value'], self.fake.account_id('1499'))

    def test_vendor_payment_as_bill_payment(self):
        move = self.bill()
        self.run_jobs()
        payment = self.pay(move)
        self.run_jobs()
        row = self.qbo('BillPayment', payment)
        self.assertEqual(row['PayType'], 'Check')
        self.assertEqual(row['CheckPayment']['BankAccountRef']['value'], self.fake.account_id('1000'))
        self.assertEqual(self.qbo('Bill', move)['Balance'], 0)

    def test_credit_note_applied_to_invoice(self):
        move = self.invoice(lines=[(self.service, 2, 100.0, None)])
        credit = self.invoice(move_type='out_refund', lines=[(self.service, 1, 100.0, None)])
        self.run_jobs()
        lines = (move | credit).line_ids.filtered(lambda ln: ln.account_id == self.receivable)
        lines.reconcile()
        job = self.run_jobs()
        self.assertEqual(job.kind, 'credit_apply')
        self.assertEqual(job.state, 'done', job.message)
        self.assertEqual(self.qbo('Invoice', move)['Balance'], 100.0)
        self.assertEqual(self.qbo('CreditMemo', credit)['Balance'], 0)

    def test_cancelled_payment_is_voided(self):
        move = self.invoice()
        self.run_jobs()
        payment = self.pay(move)
        self.run_jobs()
        payment.action_draft()
        payment.action_cancel()
        job = self.run_jobs()
        self.assertIn('voided', job.note)


@tagged('post_install', '-at_install')
class TestExportEntries(QboCase):

    def _entry(self, amount=250.0, partner=None, date='2026-11-05', post=True):
        lines = [(0, 0, {'name': 'Accrual', 'account_id': self.expense.id, 'debit': amount}),
                 (0, 0, {'name': 'Accrual', 'account_id': (self.payable if partner else self.tax_liability).id,
                         'credit': amount, 'partner_id': partner.id if partner else False})]
        move = self.env['account.move'].create({'move_type': 'entry', 'journal_id': self.misc.id, 'date': date,
                                                'ref': 'Month end', 'line_ids': lines})
        if post:
            move.action_post()
        return move

    def test_entry_of_a_chosen_journal(self):
        self.connection.write({'dir_entries': 'to_qbo', 'entry_journal_ids': [(6, 0, self.misc.ids)]})
        move = self._entry()
        self.run_jobs()
        row = self.qbo('JournalEntry', move)
        sides = sorted(ln['JournalEntryLineDetail']['PostingType'] for ln in row['Line'])
        self.assertEqual(sides, ['Credit', 'Debit'])

    def test_payable_line_carries_the_vendor(self):
        self.connection.write({'dir_entries': 'to_qbo', 'entry_journal_ids': [(6, 0, self.misc.ids)]})
        move = self._entry(partner=self.vendor)
        job = self.run_jobs()
        self.assertEqual(job.state, 'done', job.message)
        entity = [ln['JournalEntryLineDetail'].get('Entity') for ln in self.qbo('JournalEntry', move)['Line']]
        self.assertTrue(any(e and e['Type'] == 'Vendor' for e in entity))

    def test_monthly_summary(self):
        self.connection.write({'dir_entries': 'to_qbo', 'entry_journal_ids': [(6, 0, self.misc.ids)],
                               'entry_mode': 'monthly'})
        first, second = self._entry(100.0, date='2026-10-05'), self._entry(50.0, date='2026-10-20')
        self.assertFalse(self.env['qbo.job'].search([('kind', '=', 'entry')]))
        summaries = self.env['qbo.entry.summary'].build(self.connection, today=self._d('2026-11-15'))
        self.assertEqual(len(summaries), 1)
        self.assertEqual(summaries.move_ids, first | second)
        self.run_jobs()
        self.assertEqual(summaries.state, 'sent')
        row = self.fake.get('JournalEntry', summaries.qbo_id)
        self.assertEqual(sum(ln['Amount'] for ln in row['Line']), 300.0)
        self.assertEqual(row['TxnDate'], '2026-10-31')

    def _d(self, text):
        from odoo import fields
        return fields.Date.to_date(text)

    def test_estimate_and_purchase_order(self):
        self.connection.write({'dir_estimates': 'to_qbo', 'dir_purchase_orders': 'to_qbo'})
        order = self.env['sale.order'].create({'partner_id': self.partner.id, 'order_line': [
            (0, 0, {'product_id': self.service.id, 'product_uom_qty': 2, 'price_unit': 85.0})]})
        order.action_confirm()
        purchase = self.env['purchase.order'].create({'partner_id': self.vendor.id, 'order_line': [
            (0, 0, {'product_id': self.product.id, 'product_qty': 3, 'price_unit': 180.0})]})
        purchase.button_confirm()
        jobs = self.run_jobs()
        self.assertTrue(all(j.state == 'done' for j in jobs), jobs.mapped('message'))
        self.assertEqual(self.qbo('Estimate', order)['TxnStatus'], 'Accepted')
        self.assertEqual(self.qbo('PurchaseOrder', purchase)['TotalAmt'], 540.0)
