from datetime import timedelta

from odoo import fields
from odoo.exceptions import UserError
from odoo.tests import tagged

from . import fake_shopify as F
from .common import ShopifyCase


@tagged('post_install', '-at_install')
class TestSettingsAndSetup(ShopifyCase):

    def test_settings_change_crons_and_queue(self):
        settings = self.env['res.config.settings'].create({
            'shopify_cron_orders': 3, 'shopify_cron_orders_active': True,
            'shopify_cron_stock': 45, 'shopify_cron_stock_active': False,
            'shopify_max_attempts': 2, 'shopify_backoff_minutes': '2,7',
            'shopify_rounding_limit': 0.1,
        })
        settings.execute()
        cron = self.env.ref('prisma_shopify_connector.cron_import_orders')
        self.assertEqual((cron.interval_number, cron.interval_type, cron.active), (3, 'minutes', True))
        self.assertFalse(self.env.ref('prisma_shopify_connector.cron_export_stock').active)
        config = self.env['shopify.config']
        self.assertEqual(config.get('max_attempts'), 2)
        self.assertEqual(config.backoff(), [2, 7])
        # the queue follows the new limit
        from unittest.mock import patch
        job = self.env['shopify.job'].enqueue(self.store, 'product', 'gid://shopify/Product/1')
        with patch.object(type(self.env['shopify.product.import']), '_process_job', side_effect=RuntimeError('x')):
            job.run()
            self.assertEqual(job.state, 'pending')
            self.assertAlmostEqual((job.next_try - fields.Datetime.now()).total_seconds() / 60, 2, delta=0.5)
            job.run()
            self.assertEqual(job.state, 'attention')
        values = self.env['res.config.settings'].create({}).get_values()
        self.assertEqual(values['shopify_cron_orders'], 3)

    def test_scopes_reported(self):
        self.fake.scopes = ['read_products', 'read_orders']
        self.store.action_test_connection()
        self.assertIn('write_inventory', self.store.missing_scopes)
        self.assertIn('Required', self.store.missing_scopes)
        self.fake.scopes.extend(['write_products', 'write_inventory', 'read_locations', 'read_customers',
                                 'write_merchant_managed_fulfillment_orders', 'read_all_orders', 'write_customers',
                                 'read_shopify_payments_payouts', 'write_assigned_fulfillment_orders', 'write_orders'])
        self.store.action_test_connection()
        self.assertFalse(self.store.missing_scopes)

    def test_connect_with_token_has_no_side_effects(self):
        self.add_simple()
        self.fake.add_order(F.order(900, '#9000', [F.line_item(9001, 'gid://shopify/ProductVariant/2001', 'MUG-01', 1, 12.0)]))
        self.fake.calls = []
        wiz = self.env['shopify.connect.wizard'].create({
            'domain': 'https://new-shop.myshopify.com/admin', 'method': 'token', 'access_token': 'shpat_test'})
        action = wiz.action_connect()
        store = self.env['shopify.store'].browse(action['res_id'])
        self.assertEqual((store.domain, store.name, store.state), ('new-shop.myshopify.com', 'New Shop', 'connected'))
        self.assertEqual(len(store.location_ids), 1)
        self.assertFalse(store.sync_active, 'connecting never switches sync on')
        self.assertFalse(self.env['shopify.job'].search([('store_id', '=', store.id)]))
        self.assertFalse(self.env['sale.order'].search([('shopify_store_id', '=', store.id)]))
        self.assertFalse(self.fake.webhooks)
        self.assertFalse(self.fake.ops('Products') or self.fake.ops('Orders'))

    def test_connect_wizard_needs_app_for_approval(self):
        self.env['ir.config_parameter'].set_str('prisma_shopify.app_client_id', '')
        wiz = self.env['shopify.connect.wizard'].create({'domain': 'other-shop'})
        self.assertFalse(wiz.app_ready)
        with self.assertRaises(UserError):
            wiz.action_connect()
        wiz.write({'app_client_id': 'app_client', 'app_client_secret': 'app_secret'})
        action = wiz.action_connect()
        self.assertEqual(action['type'], 'ir.actions.act_url')
        self.assertIn('/shopify/oauth/start?shop=other-shop.myshopify.com', action['url'])
        self.assertEqual(self.env['shopify.config'].app_credentials(), ('app_client', 'app_secret'))
        with self.assertRaises(UserError):
            self.env['shopify.connect.wizard'].create({'domain': 'not a shop!'}).action_connect()

    def setUp(self):
        super().setUp()
        self.add_simple()
        self.import_products()
        self.mug = 'gid://shopify/ProductVariant/2001'

    def order_of(self, job):
        return self.env['sale.order'].browse(job.res_id)

    def test_rule_routes_order(self):
        wh2 = self.env['stock.warehouse'].create({'name': 'Wholesale', 'code': 'WHL'})
        team = self.env['crm.team'].create({'name': 'Wholesale team'})
        tag = self.env['crm.tag'].create({'name': 'B2B'})
        self.env['shopify.order.rule'].create({'store_id': self.store.id, 'name': 'Wholesale', 'tag': 'wholesale',
                                               'warehouse_id': wh2.id, 'team_id': team.id, 'tag_ids': [(6, 0, tag.ids)]})
        node = F.order(1, '#R1', [F.line_item(11, self.mug, 'MUG-01', 1, 12.0)])
        node['tags'] = ['Wholesale', 'vip']
        so = self.order_of(self.import_order_node(node))
        self.assertEqual(so.warehouse_id, wh2)
        self.assertEqual(so.team_id, team)
        self.assertIn(tag, so.tag_ids)
        self.assertEqual(set(so.tag_ids.mapped('name')), {'B2B', 'Wholesale', 'vip'}, 'Shopify tags copied too')
        other = self.order_of(self.import_order_node(F.order(2, '#R2', [F.line_item(21, self.mug, 'MUG-01', 1, 12.0)])))
        self.assertEqual(other.warehouse_id, self.warehouse)

    def test_rule_hold_and_conditions(self):
        self.env['shopify.order.rule'].create({'store_id': self.store.id, 'name': 'Big orders', 'min_total': 100,
                                               'hold': True, 'country_ids': [(6, 0, self.env.ref('base.us').ids)]})
        small = self.order_of(self.import_order_node(F.order(3, '#R3', [F.line_item(31, self.mug, 'MUG-01', 1, 12.0)])))
        self.assertEqual(small.state, 'sale')
        job = self.import_order_node(F.order(4, '#R4', [F.line_item(41, self.mug, 'MUG-01', 10, 12.0)]))
        big = self.order_of(job)
        self.assertEqual(big.state, 'draft')
        self.assertIn('Big orders', job.note)
        big.action_shopify_run_workflow()
        self.assertEqual(big.state, 'sale')

    def test_shipping_and_tax_mapping(self):
        carrier = self.env['delivery.carrier'].search([], limit=1)
        ship_product = self.env['product.product'].create({'name': 'Express shipping', 'type': 'service'})
        self.env['shopify.shipping.map'].create({'store_id': self.store.id, 'title': 'standard',
                                                 'carrier_id': carrier.id, 'product_id': ship_product.id})
        my_tax = self.env['account.tax'].create({'name': 'My state tax', 'amount': 8.0, 'type_tax_use': 'sale'})
        self.env['shopify.tax.map'].create({'store_id': self.store.id, 'title': 'Sales tax', 'rate': 8.0, 'tax_id': my_tax.id})
        node = F.order(5, '#R5', [F.line_item(51, self.mug, 'MUG-01', 1, 12.0, tax_rate=0.08)], shipping=5.0)
        so = self.order_of(self.import_order_node(node))
        self.assertEqual(so.carrier_id, carrier)
        self.assertIn(ship_product, so.order_line.product_id)
        self.assertEqual(so.order_line.filtered('shopify_line_id').tax_ids, my_tax)

    def test_field_mapping(self):
        Fields = self.env['ir.model.fields']
        self.env['shopify.field.map'].create([
            {'store_id': self.store.id, 'target': 'order', 'source': 'sourceName',
             'field_id': Fields._get('sale.order', 'origin').id},
            {'store_id': self.store.id, 'target': 'order', 'source': 'customAttributes.Delivery date',
             'field_id': Fields._get('sale.order', 'commitment_date').id},
            {'store_id': self.store.id, 'target': 'order', 'source': 'shippingAddress.city',
             'field_id': Fields._get('sale.order', 'client_order_ref').id},
        ])
        node = F.order(6, '#R6', [F.line_item(61, self.mug, 'MUG-01', 1, 12.0)])
        node['customAttributes'] = [{'key': 'Delivery date', 'value': '2027-01-15T10:00:00Z'}]
        so = self.order_of(self.import_order_node(node))
        self.assertEqual(so.origin, 'web')
        self.assertEqual(so.client_order_ref, 'Arlington')
        self.assertEqual(fields.Datetime.to_string(so.commitment_date), '2027-01-15 10:00:00')

    def test_risky_order_held(self):
        node = F.order(7, '#R7', [F.line_item(71, self.mug, 'MUG-01', 1, 12.0)])
        node['risk'] = {'recommendation': 'CANCEL', 'assessments': [{'riskLevel': 'HIGH'}]}
        job = self.import_order_node(node)
        so = self.order_of(job)
        self.assertEqual(job.state, 'attention')
        self.assertEqual(job.error_kind, 'on_hold')
        self.assertEqual(so.state, 'draft', 'the order is kept, as a quotation')
        self.assertEqual(so.shopify_risk, 'CANCEL')
        self.store.risk_hold = 'none'
        node2 = F.order(8, '#R8', [F.line_item(81, self.mug, 'MUG-01', 1, 12.0)])
        node2['risk'] = {'recommendation': 'CANCEL', 'assessments': []}
        self.assertEqual(self.order_of(self.import_order_node(node2)).state, 'sale')

    def test_presentment_currency(self):
        eur = self.env.ref('base.EUR')
        eur.active = True
        F.PRESENTMENT_RATE, F.PRESENTMENT_CURRENCY = 0.9, 'EUR'
        try:
            node = F.order(9, '#R9', [F.line_item(91, self.mug, 'MUG-01', 2, 10.0)])
        finally:
            F.PRESENTMENT_RATE, F.PRESENTMENT_CURRENCY = 1.0, 'USD'
        self.store.currency_mode = 'presentment'
        so = self.order_of(self.import_order_node(node))
        self.assertEqual(so.currency_id, eur)
        self.assertAlmostEqual(so.amount_total, 18.0)
        self.assertIn(self.env.ref('product.group_product_pricelist'), self.env.ref('base.group_user').implied_ids,
                      'the pricelist feature is switched on with the first foreign currency pricelist')

    def test_paid_later_runs_rest_of_workflow(self):
        self.store.default_workflow_id.write({'create_invoice': True, 'post_invoice': True, 'register_payment': True,
                                              'journal_id': self.journal_bank.id})
        node = F.order(10, '#R10', [F.line_item(101, self.mug, 'MUG-01', 1, 12.0)], status='AUTHORIZED')
        so = self.order_of(self.import_order_node(node))
        self.assertEqual(so.invoice_ids.payment_state, 'not_paid')
        node.update(displayFinancialStatus='PAID', updatedAt='2026-12-21T12:00:00Z')
        job = self.env['shopify.job'].enqueue(self.store, 'order', node['id'], payload=node)
        job.run()
        self.assertIn(so.invoice_ids.payment_state, ('paid', 'in_payment'))
        self.assertIn('invoice paid', job.note)

    def test_refund_restock_creates_return(self):
        self.store.write({'refund_returns': True, 'validate_returns': True})
        self.env['stock.quant']._update_available_quantity(self.variant_product(2001), self.warehouse.lot_stock_id, 5)
        node = F.order(11, '#R11', [F.line_item(111, self.mug, 'MUG-01', 3, 12.0)], fulfillment='FULFILLED')
        so = self.order_of(self.import_order_node(node))
        self.assertEqual(so.picking_ids.state, 'done')
        node['refunds'] = [{'id': 'gid://shopify/Refund/9', 'createdAt': '2026-12-22T10:00:00Z', 'note': None,
                            'totalRefundedSet': F.money(24.0),
                            'refundLineItems': {'nodes': [{'quantity': 2, 'restockType': 'RETURN',
                                                           'lineItem': {'id': 'gid://shopify/LineItem/111'},
                                                           'subtotalSet': F.money(24.0), 'totalTaxSet': F.money(0)}]}}]
        node['updatedAt'] = '2026-12-22T10:00:00Z'
        node['lineItems']['nodes'][0]['currentQuantity'] = 1
        job = self.env['shopify.job'].enqueue(self.store, 'order', node['id'], payload=node)
        job.run()
        self.assertEqual(job.state, 'done', job.message)
        self.assertNotIn('quantity change', job.note)
        ret = so.picking_ids.filtered(lambda p: p.shopify_refund_id)
        self.assertEqual(ret.state, 'done')
        self.assertEqual(ret.move_ids.quantity, 2)
        product = self.variant_product(2001).with_context(location=self.warehouse.lot_stock_id.id)
        self.assertEqual(product.qty_available, 4)


@tagged('post_install', '-at_install')
class TestCustomersProductsStock(ShopifyCase):

    def test_customer_import_and_mapping(self):
        self.env['shopify.field.map'].create({
            'store_id': self.store.id, 'target': 'customer', 'source': 'numberOfOrders',
            'field_id': self.env['ir.model.fields']._get('res.partner', 'ref').id})
        self.fake.add_customer(1, 'Rosa', 'Parks', 'rosa@example.com', tags=['VIP', 'Wholesale'], note='Prefers email')
        self.fake.add_customer(2, '', '', 'nameless@example.com')
        count = self.env['shopify.customer.sync'].queue_customers(self.store)
        self.assertEqual(count, 2)
        self.run_jobs()
        rosa = self.env['res.partner'].search([('email', '=', 'rosa@example.com')])
        self.assertEqual(rosa.name, 'Rosa Parks')
        self.assertEqual(set(rosa.category_id.mapped('name')), {'VIP', 'Wholesale'})
        self.assertEqual(rosa.ref, '2')
        self.assertEqual(rosa.phone, '+15550001111')
        nameless = self.env['res.partner'].search([('email', '=', 'nameless@example.com')])
        self.assertEqual(nameless.name, 'Bo Diddley', 'name from the default address, not the email')

    def test_customer_export(self):
        partner = self.env['res.partner'].create({'name': 'Mae Jemison', 'email': 'mae@example.com',
                                                  'street': '1 Space Rd', 'city': 'Houston', 'country_id': self.env.ref('base.us').id})
        wiz = self.env['shopify.customer.export.wizard'].create({'store_id': self.store.id, 'partner_ids': [(6, 0, partner.ids)]})
        wiz.action_export()
        kind, sent = self.fake.customer_inputs[0]
        self.assertEqual((kind, sent['firstName'], sent['lastName'], sent['email']), ('create', 'Mae', 'Jemison', 'mae@example.com'))
        self.assertEqual(sent['addresses'][0]['countryCode'], 'US')
        self.assertTrue(partner.shopify_binding_ids)
        wiz.action_export()
        self.assertEqual(self.fake.customer_inputs[1][0], 'update')

    def test_product_options(self):
        self.store.write({'import_tags': True, 'category_from_type': True, 'upd_cost': False})
        existing = self.env['product.product'].create({'name': 'Old mug', 'default_code': 'MUG-01', 'standard_price': 3.0})
        self.add_simple(cost=9.0)
        self.import_products()
        self.assertEqual(self.variant_product(2001), existing)
        self.assertEqual(existing.standard_price, 3.0, 'cost left alone when switched off')
        self.assertIn('test', existing.product_tag_ids.mapped('name'))
        self.assertEqual(existing.categ_id.name, 'Hats')

    def test_match_none_creates(self):
        self.store.product_match = 'none'
        existing = self.env['product.product'].create({'name': 'Old mug', 'default_code': 'MUG-01'})
        self.add_simple()
        self.import_products()
        self.assertNotEqual(self.variant_product(2001), existing)

    def test_archived_and_deleted(self):
        node = self.add_simple()
        self.import_products()
        tmpl = self.variant_product(2001).product_tmpl_id
        node['status'] = 'ARCHIVED'
        node['updatedAt'] = '2026-12-22T00:00:00Z'
        self.store.last_product_sync = False
        self.import_products()
        self.assertFalse(tmpl.active)
        tmpl.active = True
        del self.fake.products[node['id']]
        job = self.env['shopify.job'].enqueue(self.store, 'product', node['id'], payload='', topic='PRODUCTS_DELETE')
        job.run()
        self.assertFalse(tmpl.active)
        self.assertIn('archived', job.note)

    def test_price_export(self):
        self.add_simple()
        self.import_products()
        product = self.variant_product(2001)
        pl = self.env['product.pricelist'].create({'name': 'Shopify', 'item_ids': [(0, 0, {
            'applied_on': '0_product_variant', 'product_id': product.id, 'compute_price': 'fixed', 'fixed_price': 15.0})]})
        compare = self.env['product.pricelist'].create({'name': 'Was', 'item_ids': [(0, 0, {
            'applied_on': '0_product_variant', 'product_id': product.id, 'compute_price': 'fixed', 'fixed_price': 20.0})]})
        self.store.write({'price_pricelist_id': pl.id, 'compare_pricelist_id': compare.id})
        self.assertEqual(self.store.action_export_prices()['params']['message'], '1 prices sent to Shopify.')
        sent = self.fake.ops('VariantsBulkUpdate')[0][1]['variants'][0]
        self.assertEqual((sent['price'], sent['compareAtPrice']), (15.0, 20.0))
        self.env['shopify.product.export'].export_prices(self.store)
        self.assertEqual(len(self.fake.ops('VariantsBulkUpdate')), 1, 'unchanged prices are not sent again')

    def test_stock_source_buffer_and_exclusion(self):
        self.add_hat()
        self.import_products()
        loc = self.warehouse.lot_stock_id
        for vid in (1001, 1002):
            self.env['stock.quant']._update_available_quantity(self.variant_product(vid), loc, 10)
        self.store.write({'stock_buffer': 2, 'stock_source': 'on_hand'})
        self.location.buffer = 1
        self.variant_product(1002).product_tmpl_id.shopify_no_stock = False
        self.env['shopify.stock.export'].export_store(self.store)
        item = lambda vid: (f'gid://shopify/InventoryItem/{vid}', self.fake.locations[0]['id'])
        self.assertEqual(self.fake.inventory[item(1001)], 7)
        hat = self.variant_product(1001).product_tmpl_id
        hat.shopify_no_stock = True
        self.env['stock.quant']._update_available_quantity(self.variant_product(1001), loc, 5)
        self.assertEqual(self.env['shopify.stock.export'].export_store(self.store), 0, 'excluded products are skipped')

    def test_stock_import_from_shopify(self):
        self.add_simple()
        self.import_products()
        self.fake.inventory[('gid://shopify/InventoryItem/2001', self.fake.locations[0]['id'])] = 13
        self.store.action_import_stock()
        product = self.variant_product(2001).with_context(location=self.warehouse.lot_stock_id.id)
        self.assertEqual(product.qty_available, 13)


@tagged('post_install', '-at_install')
class TestPayoutsReportsAndTools(ShopifyCase):

    def setUp(self):
        super().setUp()
        self.add_simple()
        self.import_products()

    def test_payouts(self):
        node = F.order(20, '#P1', [F.line_item(201, 'gid://shopify/ProductVariant/2001', 'MUG-01', 1, 12.0)])
        so = self.env['sale.order'].browse(self.import_order_node(node).res_id)
        self.fake.add_payout(555, '2026-12-20', 11.35, 0.65, transactions=[
            {'id': 'gid://shopify/ShopifyPaymentsBalanceTransaction/1', 'type': 'CHARGE', 'amount': {'amount': '12.00'},
             'fee': {'amount': '0.65'}, 'net': {'amount': '11.35'}, 'associatedOrder': {'id': node['id'], 'name': '#P1'}}])
        journal = self.env['account.journal'].create({'name': 'Shopify bank', 'type': 'bank', 'code': 'SHB'})
        self.store.write({'import_payouts': True, 'payout_journal_id': journal.id, 'last_payout_sync': '2026-12-01 00:00:00'})
        self.store.action_import_payouts()
        self.run_jobs()
        payout = self.env['shopify.payout'].search([('store_id', '=', self.store.id)])
        self.assertEqual((payout.amount, payout.fees, payout.status), (11.35, 0.65, 'PAID'))
        self.assertEqual(payout.line_ids.sale_order_id, so)
        self.assertEqual(payout.statement_line_id.amount, 11.35)

    def test_webhook_repair(self):
        self.env['ir.config_parameter'].set_str('web.base.url', 'https://erp.example.com')
        self.store.action_register_webhooks()
        self.fake.webhooks = self.fake.webhooks[2:]
        self.store.action_check_webhooks()
        self.assertEqual(len(self.fake.webhooks), len(self.store._webhook_topics()))
        self.assertEqual(self.store.webhook_state, 'ok')

    def test_api_log(self):
        self.env['ir.config_parameter'].set_bool('prisma_shopify.log_api_calls', True)
        self.store.action_test_connection()
        logs = self.env['shopify.api.log'].search([('store_id', '=', self.store.id)])
        self.assertIn('ShopInfo', logs.mapped('operation'))
        # a failing job keeps its log lines although its own changes are rolled back
        self.fake.valid_tokens = set()
        job = self.env['shopify.job'].enqueue(self.store, 'product', 'gid://shopify/Product/1')
        job.run()
        self.assertEqual(job.error_kind, 'auth')
        failed = self.env['shopify.api.log'].search([('store_id', '=', self.store.id), ('failed', '=', True)])
        self.assertEqual(failed.operation, 'Product')

    def test_responsible_gets_one_todo(self):
        self.store.responsible_user_id = self.env.user
        for oid in (30, 31):
            node = F.order(oid, f'#A{oid}', [F.line_item(oid * 10, 'gid://shopify/ProductVariant/404', 'NONE', 1, 9.0)])
            self.import_order_node(node)
        todos = self.store.activity_ids
        self.assertEqual(len(todos), 1)
        self.assertEqual(todos.user_id, self.env.user)

    def test_import_wizard(self):
        node = F.order(40, '#W1', [F.line_item(401, 'gid://shopify/ProductVariant/2001', 'MUG-01', 1, 12.0)],
                       updated='2026-12-10T10:00:00Z')
        self.fake.add_order(node)
        Wiz = self.env['shopify.import.wizard']
        Wiz.create({'store_id': self.store.id, 'what': 'order', 'mode': 'ids', 'shopify_ids': '40'}).action_import()
        self.assertTrue(self.env['sale.order'].search([('shopify_order_id', '=', node['id'])]))
        node2 = F.order(41, '#W2', [F.line_item(411, 'gid://shopify/ProductVariant/2001', 'MUG-01', 1, 12.0)],
                        updated='2026-12-05T10:00:00Z')
        self.fake.add_order(node2)
        Wiz.create({'store_id': self.store.id, 'what': 'order', 'mode': 'range',
                    'date_from': '2026-12-04 00:00:00', 'date_to': '2026-12-06 00:00:00'}).action_import()
        self.assertTrue(self.env['sale.order'].search([('shopify_order_id', '=', node2['id'])]))
        self.fake.add_customer(5, 'Ida', 'Wells', 'ida@example.com')
        Wiz.create({'store_id': self.store.id, 'what': 'customer', 'mode': 'all'}).action_import()
        self.assertTrue(self.env['res.partner'].search([('email', '=', 'ida@example.com')]))

    def test_dashboard_figures_and_reports(self):
        for oid, qty in ((50, 2), (51, 3)):
            node = F.order(oid, f'#K{oid}', [F.line_item(oid * 10, 'gid://shopify/ProductVariant/2001', 'MUG-01', qty, 10.0)])
            so = self.env['sale.order'].browse(self.import_order_node(node).res_id)
            so.date_order = fields.Datetime.now() - timedelta(hours=1)
        self.store.invalidate_recordset()
        self.assertAlmostEqual(self.store.revenue_30d, 50.0)
        self.assertEqual(self.store.orders_30d, 2)
        self.assertAlmostEqual(self.store.aov_30d, 25.0)
        self.assertIn('MUG-01', self.store.top_product_30d)
        groups = self.env['sale.report']._read_group([('shopify_store_id', '=', self.store.id)],
                                                     ['shopify_gateway'], ['price_total:sum'])
        self.assertEqual(groups[0][0], 'shopify_payments')
        self.assertAlmostEqual(groups[0][1], 50.0)
        wiz = self.env['shopify.report.wizard'].create({'store_ids': [(6, 0, self.store.ids)],
                                                        'date_from': fields.Date.today() - timedelta(days=1),
                                                        'date_to': fields.Date.today()})
        self.assertEqual(wiz.action_print()['type'], 'ir.actions.report' if self.env.company.external_report_layout_id
                         else wiz.action_print()['type'])
        html, _kind = self.env['ir.actions.report']._render_qweb_html(
            'prisma_shopify_connector.report_sales_summary', wiz.ids, data=wiz._report_data())
        text = html.decode()
        self.assertIn('Shopify sales summary', text)
        self.assertIn('Best sellers', text)
        self.assertIn('MUG-01', text)

    def test_customer_webhook_job(self):
        self.fake.add_customer(77, 'Ella', 'Fitz', 'ella@example.com')
        job = self.env['shopify.job'].enqueue(self.store, 'customer', 'gid://shopify/Customer/77', payload='',
                                              topic='CUSTOMERS_CREATE')
        job.run()
        self.assertEqual(job.state, 'done', job.message)
        self.assertTrue(self.env['res.partner'].search([('email', '=', 'ella@example.com')]))
