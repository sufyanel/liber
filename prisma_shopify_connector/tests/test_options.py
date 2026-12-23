from odoo.tests import tagged

from . import fake_shopify as F
from .common import ShopifyCase


@tagged('post_install', '-at_install')
class TestStoreOptions(ShopifyCase):
    """Every option added to Settings in version 3 changes what happens."""

    def setUp(self):
        super().setUp()
        self.add_simple()
        self.import_products()
        self.mug = 'gid://shopify/ProductVariant/2001'
        self.mug_product = self.variant_product(2001)

    def node(self, oid, **kw):
        return F.order(oid, f'#{oid}', [F.line_item(oid * 10, self.mug, 'MUG-01', 1, 12.0)], **kw)

    def imported(self, node):
        job = self.import_order_node(node)
        return job, self.env['sale.order'].browse(job.res_id) if job.res_model == 'sale.order' else \
            self.env['sale.order'].search([('shopify_order_id', '=', node['id'])])

    # ------------------------------------------------------------------ settings page
    def test_settings_page_writes_the_chosen_store(self):
        terms = self.env.ref('account.account_payment_term_30days')
        journal = self.env['account.journal'].search([('type', '=', 'bank')], limit=1)
        settings = self.env['res.config.settings'].create({
            'shopify_store_id': self.store.id,
            'shopify_payment_term_id': terms.id,
            'shopify_import_fulfilled': False,
            'shopify_order_name_mode': 'shopify',
            'shopify_cancel_in_shopify': True,
            'shopify_wf_create_invoice': True,
            'shopify_wf_post_invoice': True,
            'shopify_wf_register_payment': True,
            'shopify_wf_journal_id': journal.id,
        })
        settings.execute()
        self.assertEqual(self.store.payment_term_id, terms)
        self.assertFalse(self.store.import_fulfilled)
        self.assertEqual(self.store.order_name_mode, 'shopify')
        self.assertTrue(self.store.cancel_in_shopify)
        self.assertTrue(self.store.default_workflow_id.register_payment)
        again = self.env['res.config.settings'].create({'shopify_store_id': self.store.id})
        self.assertEqual(again.shopify_payment_term_id, terms)
        self.assertTrue(again.shopify_wf_post_invoice)

    def test_settings_shows_app_values(self):
        self.env['ir.config_parameter'].set_str('web.base.url', 'https://erp.example.com')
        settings = self.env['res.config.settings'].create({})
        self.assertEqual(settings.shopify_redirect_url, 'https://erp.example.com/shopify/oauth/callback')
        self.assertEqual(settings.shopify_app_url, 'https://erp.example.com/shopify/install')
        self.assertIn('write_products', settings.shopify_app_scope_text)
        self.assertTrue(settings.shopify_https)

    # ------------------------------------------------------------------ which orders
    def test_shipping_status_and_pos_filters(self):
        self.store.write({'import_fulfilled': False, 'import_pos_orders': False})
        job, so = self.imported(self.node(31, fulfillment='FULFILLED'))
        self.assertFalse(so)
        self.assertIn('Shipping status FULFILLED', job.note)
        pos = self.node(32)
        pos['sourceName'] = 'pos'
        job, so = self.imported(pos)
        self.assertFalse(so)
        self.assertIn('Point of sale', job.note)
        job, so = self.imported(self.node(33, fulfillment='PARTIALLY_FULFILLED'))
        self.assertTrue(so)

    # ------------------------------------------------------------------ order values
    def test_reference_terms_note_analytic_carrier(self):
        terms = self.env.ref('account.account_payment_term_30days')
        plan = self.env['account.analytic.plan'].create({'name': 'Channels'})
        analytic = self.env['account.analytic.account'].create({'name': 'Shopify web', 'plan_id': plan.id})
        carrier = self.env['delivery.carrier'].search([], limit=1) or self.env['delivery.carrier'].create({
            'name': 'Courier', 'product_id': self.store.shipping_product_id.id})
        self.store.write({'order_name_mode': 'shopify', 'order_prefix': 'WEB-', 'payment_term_id': terms.id,
                          'note_mode': 'chatter', 'analytic_account_id': analytic.id, 'default_carrier_id': carrier.id})
        _job, so = self.imported(self.node(41))
        self.assertEqual(so.name, 'WEB-41')
        self.assertEqual(so.payment_term_id, terms)
        self.assertFalse(so.note and 'Leave at the door' in str(so.note))
        self.assertTrue(so.message_ids.filtered(lambda m: 'Leave at the door' in (m.body or '')))
        line = so.order_line.filtered('shopify_line_id')
        self.assertEqual(line.analytic_distribution, {str(analytic.id): 100})
        self.assertEqual(so.carrier_id, carrier)

    def test_odoo_taxes_with_fiscal_position(self):
        tax = self.env['account.tax'].create({'name': 'Odoo 10%', 'amount': 10.0, 'type_tax_use': 'sale'})
        other = self.env['account.tax'].create({'name': 'Export 0%', 'amount': 0.0, 'type_tax_use': 'sale'})
        self.mug_product.taxes_id = tax
        fpos = self.env['account.fiscal.position'].create({'name': 'Export'})
        other.fiscal_position_ids = fpos
        other.original_tax_ids = tax
        self.store.write({'tax_mode': 'odoo', 'fiscal_position_id': fpos.id})
        node = F.order(42, '#42', [F.line_item(420, self.mug, 'MUG-01', 1, 12.0, tax_rate=0.2)])
        job, so = self.imported(node)
        self.assertEqual(job.state, 'done', job.message)
        self.assertEqual(so.fiscal_position_id, fpos)
        self.assertEqual(so.order_line.filtered('shopify_line_id').tax_ids, other)

    # ------------------------------------------------------------------ customers
    def test_match_by_phone_and_company(self):
        known = self.env['res.partner'].create({'name': 'Known Phone', 'phone': '+15550100'})
        self.store.write({'customer_match': 'email_phone', 'customer_company': True})
        node = self.node(51, email=None)
        node['customer']['defaultPhoneNumber'] = {'phoneNumber': '+15550100'}
        _job, so = self.imported(node)
        self.assertEqual(so.partner_id, known)
        node = self.node(52, email='new@example.com', customer_first='Lin', customer_last='Wu')
        node['customer']['defaultAddress']['company'] = 'Wu Trading'
        _job, so = self.imported(node)
        self.assertEqual(so.partner_id.parent_id.name, 'Wu Trading')
        self.assertEqual(so.partner_id.commercial_partner_id, so.partner_id.parent_id)
        self.assertEqual(so.partner_id.name, 'Lin Wu')

    def test_never_match_creates_new_contact(self):
        existing = self.env['res.partner'].create({'name': 'Ada Old', 'email': 'ada@example.com'})
        self.store.customer_match = 'none'
        _job, so = self.imported(self.node(53))
        self.assertNotEqual(so.partner_id, existing)

    # ------------------------------------------------------------------ cancel, ship, invoice
    def test_cancel_in_shopify(self):
        self.store.cancel_in_shopify = True
        self.store.cancel_refund = True
        node = self.node(61)
        _job, so = self.imported(node)
        so.action_cancel()
        job = self.env['shopify.job'].search([('kind', '=', 'cancel'), ('shopify_id', '=', node['id'])])
        self.assertTrue(job)
        job.run()
        self.assertEqual(job.state, 'done', job.message)
        sent = self.fake.cancelled[0]
        self.assertEqual((sent['reason'], sent['restock']), ('OTHER', True))
        self.assertEqual(sent['refundMethod'], {'originalPaymentMethodsRefund': True})
        self.assertTrue(so.shopify_cancelled)

    def test_cancel_from_shopify_is_not_sent_back(self):
        self.store.cancel_in_shopify = True
        node = self.node(62)
        self.imported(node)
        node = dict(node, cancelledAt='2026-12-21T11:00:00Z', updatedAt='2026-12-21T11:00:00Z')
        self.import_order_node(node)
        self.assertFalse(self.env['shopify.job'].search([('kind', '=', 'cancel')]))

    def test_no_shipments_sent_when_off(self):
        self.store.export_fulfillment = False
        _job, so = self.imported(self.node(63))
        picking = so.picking_ids
        for move in picking.move_ids:
            move.quantity = move.product_uom_qty
        picking.button_validate()
        self.assertFalse(self.env['shopify.job'].search([('kind', '=', 'fulfillment')]))

    def test_invoice_emailed(self):
        self.store.default_workflow_id.write({'create_invoice': True, 'post_invoice': True,
                                              'send_invoice_email': True})
        job, so = self.imported(self.node(64))
        self.assertIn('invoice emailed', job.note)
        self.assertTrue(so.invoice_ids.is_move_sent)

    # ------------------------------------------------------------------ products
    def test_export_defaults_and_tracking(self):
        self.store.write({'export_status': 'ACTIVE', 'export_vendor': 'Prisma Goods',
                          'export_type_from_category': True, 'track_inventory': 'never'})
        categ = self.env['product.category'].create({'name': 'Bags'})
        tmpl = self.env['product.template'].create({'name': 'Bag', 'list_price': 9.0, 'categ_id': categ.id})
        self.env['shopify.export.wizard'].create({'store_id': self.store.id, 'product_tmpl_ids': [(6, 0, tmpl.ids)]}).action_export()
        sent = self.fake.ops('ProductSet')[0][1]['input']
        self.assertEqual((sent['status'], sent['vendor'], sent['productType']), ('ACTIVE', 'Prisma Goods', 'Bags'))
        self.add_simple(pid=300, vid=3001, sku='BOX-01', title='Box')
        self.import_products()
        self.assertFalse(self.variant_product(3001).is_storable)

    # ------------------------------------------------------------------ payouts
    def test_payout_gross_and_fee_lines(self):
        journal = self.env['account.journal'].create({'name': 'Shopify bank 2', 'type': 'bank', 'code': 'SHB2'})
        self.fake.add_payout(777, '2026-12-20', 95.0, 5.0)
        self.store.write({'import_payouts': True, 'payout_journal_id': journal.id, 'payout_line_mode': 'gross',
                          'last_payout_sync': '2026-12-01 00:00:00'})
        self.store.action_import_payouts()
        self.run_jobs()
        lines = self.env['account.bank.statement.line'].search([('journal_id', '=', journal.id)])
        self.assertEqual(sorted(lines.mapped('amount')), [-5.0, 100.0])
