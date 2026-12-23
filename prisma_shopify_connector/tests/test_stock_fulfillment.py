from odoo.tests import tagged

from . import fake_shopify as F
from .common import ShopifyCase


@tagged('post_install', '-at_install')
class TestStockAndShipments(ShopifyCase):

    def setUp(self):
        super().setUp()
        self.add_hat()
        self.import_products()
        self.loc = self.warehouse.lot_stock_id
        self.item = lambda vid: f'gid://shopify/InventoryItem/{vid}'
        self.shop_loc = self.fake.locations[0]['id']

    def set_qty(self, vid, qty):
        self.env['stock.quant']._update_available_quantity(self.variant_product(vid), self.loc, qty)

    def test_stock_export_sends_only_changes(self):
        self.set_qty(1001, 7)
        self.set_qty(1003, 3)
        self.fake.inventory[(self.item(1002), self.shop_loc)] = 0
        sent = self.store.with_context().env['shopify.stock.export'].export_store(self.store)
        self.assertEqual(sent, 2, 'variant 1002 already shows 0 in Shopify')
        call = self.fake.ops('InventorySet')[0]
        quantities = {q['inventoryItemId']: q for q in call[1]['input']['quantities']}
        self.assertEqual(quantities[self.item(1001)]['quantity'], 7)
        self.assertEqual(quantities[self.item(1001)]['changeFromQuantity'], 0)
        self.assertTrue(call[1]['key'])
        self.assertEqual(self.fake.inventory[(self.item(1001), self.shop_loc)], 7)
        # nothing changed: nothing sent
        self.assertEqual(self.env['shopify.stock.export'].export_store(self.store), 0)
        self.assertEqual(len(self.fake.ops('InventorySet')), 1)
        self.set_qty(1001, -2)
        self.assertEqual(self.env['shopify.stock.export'].export_store(self.store), 1)

    def test_reserved_stock_not_offered(self):
        self.set_qty(1001, 5)
        mug_order = self.env['sale.order'].create({
            'partner_id': self.env['res.partner'].create({'name': 'Buyer'}).id,
            'order_line': [(0, 0, {'product_id': self.variant_product(1001).id, 'product_uom_qty': 2})],
        })
        mug_order.action_confirm()
        self.env['shopify.stock.export'].export_store(self.store)
        self.assertEqual(self.fake.inventory[(self.item(1001), self.shop_loc)], 3, 'free quantity, not on hand')

    def test_stale_quantity_is_read_again(self):
        self.set_qty(1001, 4)
        self.fake.stale_next = 1
        sent = self.env['shopify.stock.export'].export_store(self.store)
        self.assertEqual(sent, 1)
        self.assertEqual(self.fake.inventory[(self.item(1001), self.shop_loc)], 4)

    def test_not_stocked_location_is_reported(self):
        del self.fake.inventory[(self.item(1003), self.shop_loc)]
        self.set_qty(1003, 2)
        self.env['shopify.stock.export'].export_store(self.store)
        row = self.env['shopify.stock.level'].search([('variant_binding_id.sku', '=', 'HAT-RED-M')])
        self.assertIn('Not stocked', row.note)

    def test_comparison(self):
        self.set_qty(1001, 6)
        self.fake.inventory[(self.item(1001), self.shop_loc)] = 4
        action = self.store.action_check_stock()
        rows = self.env['shopify.stock.level'].search(action['domain'] + [('has_difference', '=', True)])
        self.assertEqual(rows.sku, 'HAT-BLK-S')
        self.assertEqual(rows.difference, 2)
        self.assertFalse(self.fake.ops('InventorySet'), 'comparing changes nothing')
        rows.action_send_selected()
        self.assertEqual(self.fake.inventory[(self.item(1001), self.shop_loc)], 6)

    def test_fulfillment_on_delivery(self):
        self.set_qty(1001, 5)
        node = F.order(50, '#2050', [F.line_item(501, 'gid://shopify/ProductVariant/1001', 'HAT-BLK-S', 2, 25.0)])
        job = self.import_order_node(node)
        so = self.env['sale.order'].browse(job.res_id)
        picking = so.picking_ids
        carrier = self.env['delivery.carrier'].search([], limit=1)
        picking.write({'carrier_tracking_ref': '1Z999AA10123456784', 'carrier_id': carrier.id})
        picking.move_ids.quantity = 2
        picking.move_ids.picked = True
        picking.button_validate()
        self.assertEqual(picking.state, 'done')
        self.assertEqual(picking.shopify_fulfillment_state, 'queued')
        self.run_jobs()
        self.assertEqual(picking.shopify_fulfillment_state, 'sent')
        sent = self.fake.fulfillments[0]
        self.assertEqual(sent['trackingInfo']['number'], '1Z999AA10123456784')
        self.assertEqual(sent['lineItemsByFulfillmentOrder'][0]['fulfillmentOrderLineItems'][0]['quantity'], 2)
        self.assertTrue(sent['notifyCustomer'])

    def test_partial_delivery_sends_part(self):
        self.set_qty(1001, 5)
        node = F.order(51, '#2051', [F.line_item(511, 'gid://shopify/ProductVariant/1001', 'HAT-BLK-S', 3, 25.0)])
        so = self.env['sale.order'].browse(self.import_order_node(node).res_id)
        picking = so.picking_ids
        picking.move_ids.quantity = 1
        picking.move_ids.picked = True
        picking.with_context(skip_backorder=True).button_validate()
        self.run_jobs()
        self.assertEqual(self.fake.fulfillments[0]['lineItemsByFulfillmentOrder'][0]['fulfillmentOrderLineItems'][0]['quantity'], 1)
        backorder = so.picking_ids.filtered(lambda p: p.state not in ('done', 'cancel'))
        self.assertTrue(backorder)
        backorder.move_ids.quantity = 2
        backorder.move_ids.picked = True
        backorder.button_validate()
        self.run_jobs()
        self.assertEqual(len(self.fake.fulfillments), 2)
        self.assertEqual(self.fake.fulfillment_orders[node['id']][0]['status'], 'CLOSED')

    def test_shipment_retried_when_shopify_down(self):
        self.set_qty(1001, 5)
        node = F.order(52, '#2052', [F.line_item(521, 'gid://shopify/ProductVariant/1001', 'HAT-BLK-S', 1, 25.0)])
        so = self.env['sale.order'].browse(self.import_order_node(node).res_id)
        picking = so.picking_ids
        picking.move_ids.quantity = 1
        picking.move_ids.picked = True
        picking.button_validate()
        self.fake.timeout_next = 1
        job = self.env['shopify.job'].search([('kind', '=', 'fulfillment')])
        job.run()
        self.assertEqual(job.state, 'pending')
        self.assertEqual(job.attempts, 0, 'a timeout is not a failed attempt')
        self.assertEqual(job.transient_count, 1)
        job.next_try = '2020-01-01 00:00:00'
        job.run()
        self.assertEqual(job.state, 'done')
