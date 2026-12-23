from odoo.tests import tagged

from . import fake_shopify as F
from .common import ShopifyCase


@tagged('post_install', '-at_install')
class TestOrders(ShopifyCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.workflow = cls.store.default_workflow_id

    def setUp(self):
        super().setUp()
        self.add_hat()
        self.add_simple()
        self.import_products()
        self.black_s = 'gid://shopify/ProductVariant/1001'
        self.mug = 'gid://shopify/ProductVariant/2001'

    def order_of(self, job):
        return self.env['sale.order'].browse(job.res_id)

    def test_tax_excluded_order(self):
        node = F.order(1, '#1001', [
            F.line_item(11, self.black_s, 'HAT-BLK-S', 2, 25.0, tax_rate=0.08),
            F.line_item(12, self.mug, 'MUG-01', 1, 12.0, tax_rate=0.08),
        ], shipping=5.0, shipping_tax_rate=0.08)
        job = self.import_order_node(node)
        self.assertEqual(job.state, 'done', job.message)
        so = self.order_of(job)
        self.assertEqual(so.shopify_order_name, '#1001')
        self.assertEqual(so.state, 'sale')
        self.assertAlmostEqual(so.amount_total, float(node['totalPriceSet']['shopMoney']['amount']), places=2)
        tax = so.order_line.filtered(lambda l: l.shopify_line_id).tax_ids
        self.assertEqual(len(tax), 1)
        self.assertAlmostEqual(tax.amount, 8.0)
        self.assertFalse(tax.price_include)
        self.assertTrue(so.order_line.filtered('is_delivery'))
        self.assertEqual(so.partner_shipping_id.name, 'Grace Hopper')
        self.assertEqual(so.partner_shipping_id.parent_id, so.partner_id)
        self.assertIn('Leave at the door', so.note)
        self.assertFalse(self.env['product.pricelist'].search([('name', '=like', 'Shopify %')]),
                         'no pricelist is made for orders in the company currency')

    def test_tax_included_order_matches_total(self):
        node = F.order(2, '#1002', [
            F.line_item(21, self.black_s, 'HAT-BLK-S', 3, 25.0, tax_rate=0.2, included=True, tax_title='VAT'),
        ], shipping=4.99, shipping_tax_rate=0.2, included=True)
        job = self.import_order_node(node)
        self.assertEqual(job.state, 'done', job.message)
        so = self.order_of(job)
        self.assertAlmostEqual(so.amount_total, 79.99, places=2)
        tax = so.order_line.filtered('shopify_line_id').tax_ids
        self.assertTrue(tax.price_include)
        self.assertIn('VAT', tax.name)

    def test_discounts(self):
        node = F.order(3, '#1003', [
            F.line_item(31, self.black_s, 'HAT-BLK-S', 2, 25.0, tax_rate=0.1, discount=5.0),
            F.line_item(32, self.mug, 'MUG-01', 1, 12.0),
        ], shipping=6.0, shipping_discount=6.0)
        job = self.import_order_node(node)
        so = self.order_of(job)
        self.assertEqual(job.state, 'done', job.message)
        discount_lines = so.order_line.filtered(lambda l: l.product_id == self.store.discount_product_id)
        self.assertEqual(len(discount_lines), 2, 'one discount line per tax group (taxed hats, untaxed shipping)')
        self.assertAlmostEqual(sum(discount_lines.mapped('price_unit')), -11.0)
        self.assertAlmostEqual(so.amount_total, float(node['totalPriceSet']['shopMoney']['amount']), places=2)

    def test_properties_kept_on_line(self):
        node = F.order(4, '#1004', [F.line_item(41, self.black_s, 'HAT-BLK-S', 1, 25.0,
                                                properties={'Customization': 'A', '_customization_role': 'main'})])
        so = self.order_of(self.import_order_node(node))
        line = so.order_line.filtered('shopify_line_id')
        self.assertIn('Customization: A', line.name)
        self.assertIn('customization_role: main', line.name)

    def test_duplicate_order_not_created_twice(self):
        node = F.order(5, '#1005', [F.line_item(51, self.mug, 'MUG-01', 1, 12.0)])
        self.import_order_node(node)
        job = self.env['shopify.job'].enqueue(self.store, 'order', node['id'], payload=node)
        job.run()
        self.assertEqual(self.env['sale.order'].search_count([('shopify_order_id', '=', node['id'])]), 1)
        self.assertIn('Updated', job.note)

    def test_name_never_email(self):
        node = F.order(6, '#1006', [F.line_item(61, self.mug, 'MUG-01', 1, 12.0)],
                       customer_first='', customer_last='', email='guest@example.com')
        # the customer record has no name but its default address does
        node['customer']['defaultAddress'] = F.address('June', 'Carter')
        so = self.order_of(self.import_order_node(node))
        self.assertEqual(so.partner_id.name, 'June Carter')
        self.assertEqual(so.partner_id.email, 'guest@example.com')

    def test_existing_email_named_partner_is_repaired(self):
        partner = self.env['res.partner'].create({'name': 'ada@example.com', 'email': 'ada@example.com'})
        node = F.order(7, '#1007', [F.line_item(71, self.mug, 'MUG-01', 1, 12.0)])
        so = self.order_of(self.import_order_node(node))
        self.assertEqual(so.partner_id, partner)
        self.assertEqual(partner.name, 'Ada Lovelace')

    def test_fallback_customer(self):
        fallback = self.env['res.partner'].create({'name': 'Nordstrom partner orders'})
        node = F.order(8, '#1008', [F.line_item(81, self.mug, 'MUG-01', 1, 12.0)], customer=False, email=None,
                       gateway=None)
        job = self.import_order_node(node)
        self.assertEqual(job.state, 'attention')
        self.assertEqual(job.error_kind, 'customer_missing')
        self.assertTrue(job.fix_hint)
        self.store.fallback_partner_id = fallback
        job.action_retry()
        self.assertEqual(job.state, 'done', job.message)
        so = self.order_of(job)
        self.assertEqual(so.partner_id, fallback)
        self.assertEqual(so.partner_shipping_id.name, 'Grace Hopper', 'delivery address still from the order')

    def test_missing_product_needs_attention_then_create(self):
        node = F.order(9, '#1009', [F.line_item(91, 'gid://shopify/ProductVariant/7777', 'NEW-01', 1, 9.0)])
        node['lineItems']['nodes'][0]['product'] = {'id': 'gid://shopify/Product/777'}
        job = self.import_order_node(node)
        self.assertEqual(job.state, 'attention')
        self.assertEqual(job.error_kind, 'product_missing')
        self.assertFalse(self.env['sale.order'].search([('shopify_order_id', '=', node['id'])]), 'nothing half created')
        self.fake.add_product(F.product(777, 'New Cap', [F.variant(7777, 'NEW-01', 9.0)]))
        self.store.create_products = True
        job.action_retry()
        self.assertEqual(job.state, 'done', job.message)

    def test_status_filter(self):
        node = F.order(10, '#1010', [F.line_item(101, self.mug, 'MUG-01', 1, 12.0)], status='PENDING')
        job = self.import_order_node(node)
        self.assertEqual(job.state, 'done')
        self.assertIn('not imported', job.note)
        self.assertFalse(job.res_id)

    def test_test_orders_skipped(self):
        node = F.order(11, '#1011', [F.line_item(111, self.mug, 'MUG-01', 1, 12.0)], test=True)
        job = self.import_order_node(node)
        self.assertIn('Test order', job.note)

    def test_cancel_after_import(self):
        node = F.order(12, '#1012', [F.line_item(121, self.mug, 'MUG-01', 1, 12.0)])
        so = self.order_of(self.import_order_node(node))
        node['cancelledAt'] = '2026-12-21T12:00:00Z'
        node['updatedAt'] = '2026-12-21T12:00:00Z'
        job = self.env['shopify.job'].enqueue(self.store, 'order', node['id'], payload=node)
        job.run()
        self.assertEqual(job.state, 'done', job.message)
        self.assertEqual(so.state, 'cancel')
        self.assertTrue(so.shopify_cancelled)

    def test_cancel_after_delivery_needs_attention(self):
        node = F.order(13, '#1013', [F.line_item(131, self.mug, 'MUG-01', 1, 12.0)], fulfillment='FULFILLED')
        so = self.order_of(self.import_order_node(node))
        self.assertEqual(so.picking_ids.state, 'done', 'fulfilled orders get their delivery validated')
        self.assertEqual(so.picking_ids.shopify_fulfillment_state, 'skipped')
        self.assertFalse(self.env['shopify.job'].search([('kind', '=', 'fulfillment')]), 'nothing sent back to Shopify')
        node['cancelledAt'] = '2026-12-21T12:00:00Z'
        node['updatedAt'] = '2026-12-21T12:00:00Z'
        job = self.env['shopify.job'].enqueue(self.store, 'order', node['id'], payload=node)
        job.run()
        self.assertEqual(job.state, 'attention')
        self.assertEqual(job.error_kind, 'cannot_cancel')

    def test_workflow_invoice_and_payment(self):
        self.workflow.write({'create_invoice': True, 'post_invoice': True, 'register_payment': True,
                             'journal_id': self.journal_bank.id})
        node = F.order(14, '#1014', [F.line_item(141, self.mug, 'MUG-01', 2, 12.0, tax_rate=0.05)])
        so = self.order_of(self.import_order_node(node))
        invoice = so.invoice_ids
        self.assertEqual(invoice.state, 'posted')
        self.assertIn(invoice.payment_state, ('paid', 'in_payment'))
        self.assertAlmostEqual(invoice.amount_total, 25.2)
        self.assertEqual(self.env['shopify.gateway'].search([('store_id', '=', self.store.id)]).name, 'shopify_payments')

    def test_gateway_workflow(self):
        manual = self.env['shopify.workflow'].create({'name': 'Cash on delivery', 'confirm_order': False})
        self.env['shopify.gateway'].create({'store_id': self.store.id, 'name': 'Cash on Delivery (COD)', 'workflow_id': manual.id})
        node = F.order(15, '#1015', [F.line_item(151, self.mug, 'MUG-01', 1, 12.0)], gateway='Cash on Delivery (COD)')
        so = self.order_of(self.import_order_node(node))
        self.assertEqual(so.state, 'draft')

    def test_refund_creates_credit_note(self):
        self.workflow.write({'create_invoice': True, 'post_invoice': True})
        node = F.order(16, '#1016', [F.line_item(161, self.mug, 'MUG-01', 2, 12.0)], shipping=5.0)
        so = self.order_of(self.import_order_node(node))
        node['refunds'] = [{'id': 'gid://shopify/Refund/1', 'createdAt': '2026-12-22T10:00:00Z', 'note': None,
                            'totalRefundedSet': F.money(17.0),
                            'refundLineItems': {'nodes': [{'quantity': 1, 'lineItem': {'id': 'gid://shopify/LineItem/161'},
                                                           'subtotalSet': F.money(12.0), 'totalTaxSet': F.money(0)}]}}]
        node['updatedAt'] = '2026-12-22T10:00:00Z'
        job = self.env['shopify.job'].enqueue(self.store, 'order', node['id'], payload=node)
        job.run()
        self.assertEqual(job.state, 'done', job.message)
        credit = so.invoice_ids.filtered(lambda m: m.move_type == 'out_refund')
        self.assertEqual(credit.state, 'posted')
        self.assertAlmostEqual(credit.amount_total, 17.0)
        self.assertEqual(credit.shopify_refund_id, 'gid://shopify/Refund/1')
        job2 = self.env['shopify.job'].enqueue(self.store, 'order', node['id'], payload=node)
        job2.run()
        self.assertEqual(len(so.invoice_ids.filtered(lambda m: m.move_type == 'out_refund')), 1, 'refund only once')

    def test_refund_before_import_uses_current_quantity(self):
        refunds = [{'id': 'gid://shopify/Refund/2', 'createdAt': '2026-12-21T09:30:00Z', 'note': None,
                    'totalRefundedSet': F.money(12.0),
                    'refundLineItems': {'nodes': [{'quantity': 1, 'lineItem': {'id': 'gid://shopify/LineItem/171'},
                                                   'subtotalSet': F.money(12.0), 'totalTaxSet': F.money(0)}]}}]
        node = F.order(17, '#1017', [F.line_item(171, self.mug, 'MUG-01', 2, 12.0, current_qty=1)],
                       refunds=refunds, status='PARTIALLY_REFUNDED')
        job = self.import_order_node(node)
        self.assertEqual(job.state, 'done', job.message)
        so = self.order_of(job)
        self.assertEqual(so.order_line.filtered('shopify_line_id').product_uom_qty, 1)
        self.assertAlmostEqual(so.amount_total, 12.0)

    def test_small_rounding_difference_gets_a_line(self):
        node = F.order(18, '#1018', [F.line_item(181, self.mug, 'MUG-01', 1, 12.0)], total_override=12.03)
        job = self.import_order_node(node)
        self.assertEqual(job.state, 'done', job.message)
        so = self.order_of(job)
        self.assertAlmostEqual(so.amount_total, 12.03)
        self.assertTrue(so.order_line.filtered(lambda l: 'Rounding' in l.name))

    def test_large_difference_needs_attention(self):
        node = F.order(19, '#1019', [F.line_item(191, self.mug, 'MUG-01', 1, 12.0)], total_override=20.0)
        job = self.import_order_node(node)
        self.assertEqual(job.state, 'attention')
        self.assertEqual(job.error_kind, 'total_mismatch')

    def test_tip_and_gift_card(self):
        node = F.order(20, '#1020', [F.line_item(201, None, None, 1, 50.0, gift_card=True, requires_shipping=False)],
                       tip=3.0)
        job = self.import_order_node(node)
        self.assertEqual(job.state, 'done', job.message)
        so = self.order_of(job)
        self.assertIn(self.store.gift_card_product_id, so.order_line.product_id)
        self.assertIn(self.store.tip_product_id, so.order_line.product_id)
        self.assertAlmostEqual(so.amount_total, 53.0)

    def test_poll_queues_orders_and_skips_unchanged(self):
        self.fake.add_order(F.order(21, '#1021', [F.line_item(211, self.mug, 'MUG-01', 1, 12.0)]))
        self.fake.add_order(F.order(22, '#1022', [F.line_item(221, self.mug, 'MUG-01', 1, 12.0)]))
        self.fake.add_order(F.order(23, '#1023', [F.line_item(231, self.mug, 'MUG-01', 1, 12.0)]))
        count = self.env['shopify.order.import'].queue_orders(self.store)
        self.assertEqual(count, 3)
        self.run_jobs()
        self.assertEqual(self.env['sale.order'].search_count([('shopify_store_id', '=', self.store.id)]), 3)
        self.store.last_order_sync = '2026-12-01 00:00:00'
        self.assertEqual(self.env['shopify.order.import'].queue_orders(self.store), 0, 'unchanged orders are not queued again')

    def test_quotation_follows_address_change(self):
        manual = self.env['shopify.workflow'].create({'name': 'Review first', 'confirm_order': False})
        self.store.default_workflow_id = manual
        node = F.order(25, '#1025', [F.line_item(251, self.mug, 'MUG-01', 1, 12.0)])
        so = self.order_of(self.import_order_node(node))
        node['shippingAddress'] = F.address('Grace', 'Hopper', '77 New Rd', 'Boston', '02101', 'US', 'MA')
        node['updatedAt'] = '2026-12-21T11:00:00Z'
        job = self.env['shopify.job'].enqueue(self.store, 'order', node['id'], payload=node)
        job.run()
        self.assertEqual(so.partner_shipping_id.street, '77 New Rd')
        self.assertIn('refreshed', job.note)

    def test_order_prefix(self):
        self.store.write({'order_name_mode': 'shopify', 'order_prefix': 'SHOP-'})
        so = self.order_of(self.import_order_node(F.order(24, '#1024', [F.line_item(241, self.mug, 'MUG-01', 1, 12.0)])))
        self.assertEqual(so.name, 'SHOP-1024')
