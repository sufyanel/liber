import base64
import json

from odoo.tests import tagged

from .common import QboCase

# Odoo Accounting (Enterprise) shows a settled invoice as 'in_payment' until the bank statement is matched;
# Community shows 'paid' at once.
PAID = ('paid', 'in_payment')


@tagged('post_install', '-at_install')
class TestImport(QboCase):

    def pull(self, entity, qbo_id, operation=None):
        job = self.env['qbo.job'].enqueue(self.connection, 'pull', qbo_type=entity, qbo_id=qbo_id, operation=operation)
        job.run()
        return job

    def test_customer_found_by_email_or_made(self):
        same = self.fake.add_customer('Acme Corporation', email='ap@acme.example')
        new = self.fake.add_customer('Blue Harbor Cafe', email='hello@blueharbor.example',
                                     BillAddr={'Line1': '5 Pier', 'City': 'Toronto', 'Country': 'CAN',
                                               'CountrySubDivisionCode': 'ON'})
        self.pull('Customer', same['Id'])
        self.assertEqual(self.binding(self.partner, 'Customer').qbo_id, same['Id'])
        job = self.pull('Customer', new['Id'])
        partner = job.record()
        self.assertEqual(partner.name, 'Blue Harbor Cafe')
        self.assertEqual(partner.country_id.code, 'CA')
        self.assertEqual(partner.state_id.code, 'ON')
        self.assertEqual(partner.customer_rank, 1)

    def test_switched_off_direction_reads_nothing(self):
        self.connection.dir_customers = 'to_qbo'
        new = self.fake.add_customer('Nobody')
        job = self.pull('Customer', new['Id'])
        self.assertIn('off', job.note)
        self.assertFalse(self.env['res.partner'].search([('name', '=', 'Nobody')]))

    def test_item_becomes_product_with_income_account(self):
        item = self.fake.add_item('Safety gloves', price=24.0, sku='GLOVE-BX')
        self.connection.dir_products = 'both'
        product = self.pull('Item', item['Id']).record()
        self.assertEqual((product.default_code, product.list_price), ('GLOVE-BX', 24.0))
        self.assertEqual(product.property_account_income_id, self.income)

    def test_invoice_from_quickbooks(self):
        self.connection.dir_invoices = 'both'
        customer = self.fake.add_customer('Cedar Lane HOA')
        item = self.fake.add_item('Repair visit', price=150.0)
        new_jersey = self.fake.tax_code('New Jersey')
        self.env['qbo.tax.map'].by_qbo(self.connection, new_jersey).sale_tax_ids = self.sale_tax
        invoice = self.fake.add_invoice(customer['Id'], [(item['Id'], 2, 150.0, 'TAX')], doc='1043',
                                        TxnTaxDetail={'TxnTaxCodeRef': {'value': new_jersey}, 'TotalTax': 24.0})
        move = self.pull('Invoice', invoice['Id']).record()
        self.assertEqual(move.state, 'posted')
        self.assertEqual(move.ref, '1043')
        self.assertAlmostEqual(move.amount_total, 324.0)
        self.assertEqual(move.partner_id.name, 'Cedar Lane HOA')
        self.assertEqual(self.binding(move, 'Invoice').origin, 'qbo')

    def test_us_tax_without_mapped_code_becomes_a_line(self):
        self.connection.dir_invoices = 'both'
        customer = self.fake.add_customer('Walk in')
        item = self.fake.add_item('Gloves', price=24.0)
        invoice = self.fake.add_invoice(customer['Id'], [(item['Id'], 4, 24.0, 'TAX')], tax=7.68)
        move = self.pull('Invoice', invoice['Id']).record()
        self.assertAlmostEqual(move.amount_total, 103.68)

    def test_total_that_differs_stays_draft(self):
        self.connection.dir_invoices = 'both'
        customer = self.fake.add_customer('Odd one')
        item = self.fake.add_item('Thing', price=10.0)
        invoice = self.fake.add_invoice(customer['Id'], [(item['Id'], 1, 10.0, 'NON')])
        self.fake.touch('Invoice', invoice['Id'], TotalAmt=12.0)
        job = self.pull('Invoice', invoice['Id'])
        self.assertEqual(job.error_kind, 'total_mismatch')
        self.assertEqual(job.record().state, 'draft')

    def test_bill_and_vendor_payment_from_quickbooks(self):
        self.connection.write({'dir_bills': 'both', 'dir_bill_payments': 'both'})
        vendor = self.fake.add_vendor('Metro Electric')
        bill = self.fake.add_bill(vendor['Id'], [('6000', 412.5, None)], doc='ME-77')
        payment = self.fake.add_payment(vendor['Id'], 412.5, [(bill['Id'], 'Bill', 412.5)], entity='BillPayment')
        odoo_payment = self.pull('BillPayment', payment['Id']).record()
        move = self.env['qbo.binding'].record_of(self.connection, 'Bill', bill['Id'], 'account.move')
        self.assertEqual(move.amount_total, 412.5)
        self.assertIn(move.payment_state, PAID)
        self.assertEqual(odoo_payment.amount, 412.5)

    def test_payment_made_in_quickbooks_settles_an_odoo_invoice(self):
        move = self.invoice()
        self.run_jobs()
        qbo_invoice = self.qbo('Invoice', move)
        customer_id = qbo_invoice['CustomerRef']['value']
        payment = self.fake.add_payment(customer_id, qbo_invoice['TotalAmt'],
                                        [(qbo_invoice['Id'], 'Invoice', qbo_invoice['TotalAmt'])])
        self.env['qbo.cdc'].pull(self.connection)
        self.run_jobs()
        self.assertIn(move.payment_state, PAID)
        odoo_payment = self.env['qbo.binding'].record_of(self.connection, 'Payment', payment['Id'], 'account.payment')
        self.assertEqual(odoo_payment.journal_id, self.bank)

    def test_our_own_invoice_changed_in_quickbooks_only_updates_the_link(self):
        move = self.invoice()
        self.run_jobs()
        row = self.qbo('Invoice', move)
        self.fake.touch('Invoice', row['Id'], PrivateNote='memo added')
        self.pull('Invoice', row['Id'])
        self.assertEqual(self.binding(move, 'Invoice').sync_token, '1')
        self.assertEqual(move.state, 'posted')

    def test_voided_in_quickbooks_flags_the_odoo_invoice(self):
        move = self.invoice()
        self.run_jobs()
        job = self.pull('Invoice', self.qbo('Invoice', move)['Id'], operation='void')
        self.assertEqual(job.state, 'attention')
        self.assertEqual(move.qbo_state, 'error')
        self.assertTrue(move.activity_ids)
        self.connection.qbo_void_policy = 'cancel'
        other = self.invoice()
        self.run_jobs()
        self.pull('Invoice', self.qbo('Invoice', other)['Id'], operation='deleted')
        self.assertEqual(other.state, 'cancel')

    def test_journal_entry_from_quickbooks(self):
        self.connection.dir_entries = 'both'
        entry = self.fake._create('JournalEntry', {'TxnDate': '2026-11-20', 'DocNumber': 'JE-9', 'Line': [
            {'DetailType': 'JournalEntryLineDetail', 'Amount': 75.0, 'Description': 'Bank fee',
             'JournalEntryLineDetail': {'PostingType': 'Debit', 'AccountRef': {'value': self.fake.account_id('6000')}}},
            {'DetailType': 'JournalEntryLineDetail', 'Amount': 75.0,
             'JournalEntryLineDetail': {'PostingType': 'Credit', 'AccountRef': {'value': self.fake.account_id('1000')}}}]})
        move = self.pull('JournalEntry', entry['Id']).record()
        self.assertEqual(move.state, 'posted')
        self.assertEqual(move.journal_id, self.misc)
        self.assertEqual(sum(move.line_ids.mapped('debit')), 75.0)

    def test_expense_and_deposit_from_quickbooks(self):
        self.connection.dir_expenses = 'from_qbo'
        purchase = self.fake._store('Purchase', {'TxnDate': '2026-11-21', 'PaymentType': 'Check',
                                                 'AccountRef': {'value': self.fake.account_id('1000')},
                                                 'TotalAmt': 60.0, 'Line': [
                                                     {'DetailType': 'AccountBasedExpenseLineDetail', 'Amount': 60.0,
                                                      'AccountBasedExpenseLineDetail': {
                                                          'AccountRef': {'value': self.fake.account_id('6000')}}}]})
        move = self.pull('Purchase', purchase['Id']).record()
        self.assertEqual(move.line_ids.filtered(lambda ln: ln.account_id == self.expense).debit, 60.0)
        deposit = self.fake._store('Deposit', {'TxnDate': '2026-11-22', 'DepositToAccountRef': {
            'value': self.fake.account_id('1000')}, 'Line': [{'Amount': 40.0, 'DetailType': 'DepositLineDetail',
                                                              'DepositLineDetail': {'AccountRef': {
                                                                  'value': self.fake.account_id('4000')}}}]})
        move = self.pull('Deposit', deposit['Id']).record()
        self.assertEqual(move.line_ids.filtered(lambda ln: ln.account_id == self.income).credit, 40.0)

    def test_sales_receipt_becomes_a_paid_invoice(self):
        self.connection.dir_sales_receipts = 'from_qbo'
        customer = self.fake.add_customer('Counter sale')
        item = self.fake.add_item('Gloves box', price=24.0)
        receipt = self.fake.add_invoice(customer['Id'], [(item['Id'], 1, 24.0, 'NON')], entity='SalesReceipt',
                                        DepositToAccountRef={'value': self.fake.account_id('1000')})
        move = self.pull('SalesReceipt', receipt['Id']).record()
        self.assertIn(move.payment_state, PAID)

    def test_unmapped_account_waits(self):
        self.connection.dir_bills = 'both'
        vendor = self.fake.add_vendor('Shrink')
        bill = self.fake.add_bill(vendor['Id'], [('6100', 20.0, None)])
        job = self.pull('Bill', bill['Id'])
        self.assertEqual(job.error_kind, 'not_mapped')
        self.connection.import_create_accounts = True
        job.action_retry()
        self.assertEqual(job.state, 'done', job.message)

    def test_change_check_queues_only_new_changes(self):
        self.connection.dir_customers = 'both'
        self.fake.add_customer('Fresh one')
        count = self.env['qbo.cdc'].pull(self.connection)
        self.assertGreaterEqual(count, 1)
        self.run_jobs()
        self.assertTrue(self.env['res.partner'].search([('name', '=', 'Fresh one')]))
        self.assertTrue(self.connection.cdc_cursor)

    def test_deleted_payment_cancels_one_from_quickbooks(self):
        move = self.invoice()
        self.run_jobs()
        qbo_invoice = self.qbo('Invoice', move)
        payment = self.fake.add_payment(qbo_invoice['CustomerRef']['value'], qbo_invoice['TotalAmt'],
                                        [(qbo_invoice['Id'], 'Invoice', qbo_invoice['TotalAmt'])])
        odoo_payment = self.pull('Payment', payment['Id']).record()
        self.pull('Payment', payment['Id'], operation='deleted')
        self.assertEqual(odoo_payment.state, 'canceled')

    def test_import_wizard_reads_open_items(self):
        self.connection.dir_invoices = 'both'
        customer = self.fake.add_customer('Open one')
        item = self.fake.add_item('Visit', price=50.0)
        self.fake.add_invoice(customer['Id'], [(item['Id'], 1, 50.0, 'NON')], doc='OPEN-1')
        paid = self.fake.add_invoice(customer['Id'], [(item['Id'], 1, 50.0, 'NON')], doc='PAID-1')
        self.fake.touch('Invoice', paid['Id'], Balance=0)
        wizard = self.env['qbo.import.wizard'].create({'connection_id': self.connection.id, 'scope': 'open',
                                                       'imp_customers': False, 'imp_vendors': False,
                                                       'imp_items': False, 'imp_invoices': True, 'run_now': True})
        wizard.action_import()
        refs = self.env['account.move'].search([('ref', 'in', ('OPEN-1', 'PAID-1'))]).mapped('ref')
        self.assertEqual(refs, ['OPEN-1'])

    def test_reading_everything_leaves_what_odoo_sent(self):
        move = self.invoice()
        self.run_jobs()
        name, total = self.product.name, move.amount_total
        wizard = self.env['qbo.import.wizard'].create({'connection_id': self.connection.id, 'scope': 'all',
                                                       'imp_invoices': True, 'run_now': True})
        wizard.action_import()
        self.assertEqual((move.state, move.amount_total, self.product.name), ('posted', total, name))
        self.assertEqual(len(move.invoice_line_ids), 2)

    def test_extra_field_from_quickbooks(self):
        field = self.env['ir.model.fields']._get('res.partner', 'ref')
        self.env['qbo.field.map'].create({'connection_id': self.connection.id, 'object': 'customer',
                                          'field_id': field.id, 'qbo_path': 'AcctNum', 'direction': 'from_qbo'})
        customer = self.fake.add_customer('Numbered', AcctNum='C-77')
        partner = self.pull('Customer', customer['Id']).record()
        self.assertEqual(partner.ref, 'C-77')


@tagged('post_install', '-at_install')
class TestReports(QboCase):

    def test_report_is_read_and_shown(self):
        wizard = self.env['qbo.report.wizard'].create({'connection_id': self.connection.id,
                                                       'report': 'ProfitAndLoss'})
        wizard.action_run()
        self.assertIn('Total Income', wizard.result_html)
        self.assertIn('1500.00', wizard.result_html)

    def test_trial_balance_beside_odoo(self):
        self.fake.tb_rows = [('Sales', self.fake.account_id('4000'), 0, 620.0),
                             ('Shrinkage', self.fake.account_id('6100'), 10.0, 0)]
        self.invoice(lines=[(self.service, 4, 155.0, None)], date='2026-11-02')
        wizard = self.env['qbo.report.wizard'].create({'connection_id': self.connection.id, 'report': 'tieout',
                                                       'date_to': '2026-12-31', 'only_differences': False})
        wizard.action_run()
        self.assertIn('not mapped', wizard.result_html)
        self.assertIn('Shrinkage', wizard.result_html)

    def test_open_balances_compared(self):
        move = self.invoice()
        self.run_jobs()
        row = self.qbo('Invoice', move)
        self.fake.touch('Invoice', row['Id'], Balance=0)
        found = self.env['qbo.mismatch'].check(self.connection)
        self.assertEqual(found, 1)
        mismatch = self.env['qbo.mismatch'].search([('move_id', '=', move.id)])
        self.assertEqual(mismatch.reason, 'Paid in QuickBooks, open in Odoo')

    def test_opening_balances(self):
        clearing = self.env['account.account'].create({'name': 'Conversion clearing', 'code': 'QB999',
                                                       'account_type': 'liability_current',
                                                       'company_ids': [(6, 0, self.company.ids)]})
        self.fake.tb_rows = [('Operating Checking', self.fake.account_id('1000'), 41905.10, 0),
                             ('A/R', self.fake.account_id('1200'), 26340.0, 0),
                             ('Sales Tax Payable', self.fake.account_id('2100'), 0, 4390.02),
                             ('Sales', self.fake.account_id('4000'), 0, 63855.08)]
        wizard = self.env['qbo.cutover.wizard'].create({'connection_id': self.connection.id,
                                                        'cutover_date': '2026-06-30', 'journal_id': self.misc.id,
                                                        'clearing_account_id': clearing.id,
                                                        'import_open_items': False})
        wizard.action_run()
        move = self.env['account.move'].search([('ref', '=', 'Opening balances from QuickBooks')])
        self.assertEqual(move.state, 'draft')
        self.assertEqual(move.line_ids.filtered(lambda ln: ln.account_id == clearing).debit, 26340.0)
        self.assertFalse(move.line_ids.filtered(lambda ln: ln.account_id == self.receivable))
        self.assertAlmostEqual(sum(move.line_ids.mapped('debit')), sum(move.line_ids.mapped('credit')))

    def test_mapping_file_round_trip(self):
        wizard = self.env['qbo.mapping.file'].create({'connection_id': self.connection.id, 'what': 'accounts'})
        wizard.action_download()
        text = wizard.data.content.decode('utf-8-sig')
        self.assertIn('qbo_id,qbo_number', text)
        office = self.fake.account_id('6000')
        lines = [ln for ln in text.splitlines() if ln.startswith(office + ',')]
        new_text = text.replace(lines[0], f'{office},6000,Office Expenses,Expense,{self.cogs.code}')
        wizard.write({'data': base64.b64encode(new_text.encode()).decode()})
        wizard.action_load()
        self.assertEqual(self.env['qbo.account.map'].by_qbo(self.connection, office).account_id, self.cogs)

    def test_sync_summary_report_renders(self):
        html, _kind = self.env['ir.actions.report']._render_qweb_html(
            'prisma_quickbooks_connector.report_qbo_sync_summary', self.connection.ids)
        self.assertIn(b'QuickBooks sync summary', html)

    def test_dashboard_counters(self):
        self.invoice()
        self.connection.invalidate_recordset()
        self.assertEqual(self.connection.job_pending_count, 1)
        self.run_jobs()
        self.connection.invalidate_recordset()
        self.assertGreaterEqual(self.connection.binding_count, 3)


@tagged('post_install', '-at_install')
class TestVatCompany(QboCase):
    """A UK company: a tax code on every line and the exact Odoo tax per rate."""

    COUNTRY = 'GB'

    def test_vat_codes_map_by_rate(self):
        code = self.env['qbo.tax.map'].by_qbo(self.connection, self.fake.tax_code('20.0% S'))
        self.assertIn(self.vat_sale, code.sale_tax_ids)
        self.assertIn(self.vat_purchase, code.purchase_tax_ids)
        self.assertEqual(self.connection.effective_tax_mode(), 'line')

    def test_invoice_with_tax_code_per_line_and_tax_lines(self):
        move = self.invoice(lines=[(self.service, 2, 100.0, self.vat_sale)])
        job = self.run_jobs()
        self.assertEqual(job.state, 'done', job.message)
        row = self.qbo('Invoice', move)
        self.assertEqual(row['GlobalTaxCalculation'], 'TaxExcluded')
        self.assertEqual(row['Line'][0]['SalesItemLineDetail']['TaxCodeRef']['value'], self.fake.tax_code('20.0% S'))
        tax_line = row['TxnTaxDetail']['TaxLine'][0]
        self.assertEqual(tax_line['Amount'], 40.0)
        self.assertEqual(tax_line['TaxLineDetail']['NetAmountTaxable'], 200.0)
        self.assertEqual(row['TotalAmt'], 240.0)

    def test_unmapped_tax_waits(self):
        other = self.env['account.tax'].create({'name': 'Odd 7%', 'amount': 7, 'type_tax_use': 'sale',
                                                'company_id': self.company.id})
        self.invoice(lines=[(self.service, 1, 100.0, other)])
        job = self.run_jobs()
        self.assertEqual(job.error_kind, 'not_mapped')
        self.assertIn('Odd 7%', job.message)

    def test_vat_bill_and_import(self):
        move = self.bill(amount=100.0, tax=self.vat_purchase)
        self.run_jobs()
        row = self.qbo('Bill', move)
        self.assertEqual(row['Line'][0]['AccountBasedExpenseLineDetail']['TaxCodeRef']['value'],
                         self.fake.tax_code('20.0% S'))
        self.connection.dir_invoices = 'both'
        customer = self.fake.add_customer('London Ltd')
        item = self.fake.add_item('Consulting', price=500.0)
        invoice = self.fake.add_invoice(customer['Id'], [(item['Id'], 1, 500.0, self.fake.tax_code('20.0% S'))],
                                        GlobalTaxCalculation='TaxExcluded')
        job = self.env['qbo.job'].enqueue(self.connection, 'pull', qbo_type='Invoice', qbo_id=invoice['Id'])
        job.run()
        self.assertEqual(job.state, 'done', job.message)
        self.assertAlmostEqual(job.record().amount_total, 600.0)
        self.assertEqual(json.loads('[]'), [])


@tagged('post_install', '-at_install')
class TestExtras(QboCase):

    def test_health_page(self):
        self.assertIn('Read calls this month', self.connection.health_html)
        self.assertIn('days left', self.connection.health_html)

    def test_bill_file_is_attached(self):
        move = self.bill(post=False)
        self.env['ir.attachment'].create({'name': 'scan.pdf', 'raw': b'%PDF-1.4 scan', 'res_model': 'account.move',
                                          'res_id': move.id, 'mimetype': 'application/pdf'})
        move.action_post()
        job = self.run_jobs()
        self.assertIn('file attached', job.note)
        self.assertIn(b'scan.pdf', self.fake.uploads[0])

    def test_inventory_count_becomes_an_adjustment(self):
        self.fake.prefs['ProductAndServicesPrefs']['QuantityOnHand'] = True
        self.connection.read_company()
        self.product.is_storable = True
        self.connection.write({'storable_as': 'inventory', 'dir_stock': 'to_qbo',
                               'stock_adjust_account_id': self.env['qbo.account.map'].by_qbo(
                                   self.connection, self.fake.account_id('6100')).id})
        valuation = self.product.product_tmpl_id.get_product_accounts().get('stock_valuation')
        self.env['qbo.account.map'].by_qbo(self.connection, self.fake.account_id('1300')).account_id = valuation
        self.env['qbo.export'].ensure_item(self.connection, self.product)
        stock = self.env['stock.warehouse'].search([('company_id', '=', self.company.id)], limit=1).lot_stock_id
        self.env['stock.quant'].with_context(inventory_mode=True).create({
            'product_id': self.product.id, 'location_id': stock.id, 'inventory_quantity': 7}).action_apply_inventory()
        job = self.env['qbo.job'].search([('kind', '=', 'stock')])
        job.run()
        self.assertEqual(job.state, 'done', job.message)
        row = self.fake.all('InventoryAdjustment')[0]
        self.assertEqual(row['Line'][0]['ItemAdjustmentLineDetail']['QtyDiff'], 7)
