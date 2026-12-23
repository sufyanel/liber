import json

from odoo.tests import tagged

from . import fake_shopify as F
from .common import ShopifyCase


@tagged('post_install', '-at_install')
class TestProducts(ShopifyCase):

    def test_import_product_with_variants(self):
        self.add_hat()
        jobs = self.import_products()
        self.assertEqual(jobs.mapped('state'), ['done'])
        binding = self.env['shopify.product.binding'].search([('store_id', '=', self.store.id)])
        self.assertEqual(len(binding), 1)
        tmpl = binding.product_tmpl_id
        self.assertEqual(tmpl.name, 'Trucker Hat')
        self.assertEqual(len(tmpl.product_variant_ids), 4, 'Odoo builds all combinations')
        self.assertEqual(len(binding.variant_ids), 3)
        red = self.variant_product(1003)
        self.assertEqual(red.default_code, 'HAT-RED-M')
        self.assertEqual(red.barcode, '4006381333931')
        self.assertAlmostEqual(red.standard_price, 9.0)
        digits = self.env['decimal.precision'].precision_get('Stock Weight')
        self.assertAlmostEqual(red.weight, round(0.125, digits))
        self.assertEqual(
            sorted(red.product_template_attribute_value_ids.mapped('name')), ['M', 'Red'])
        self.assertTrue(tmpl.is_storable)
        self.assertEqual(tmpl.list_price, 25.0)
        self.assertEqual(binding.variant_ids.filtered(lambda v: v.sku == 'HAT-RED-M').price, 27.0)

    def test_second_run_skips_unchanged(self):
        self.add_hat()
        self.import_products()
        self.store.last_product_sync = False
        jobs = self.import_products()
        self.assertEqual(jobs.mapped('note'), ['No change'])

    def test_matches_existing_product_by_sku(self):
        existing = self.env['product.product'].create({'name': 'Mug already in Odoo', 'default_code': 'MUG-01',
                                                       'type': 'consu', 'is_storable': True})
        self.add_simple()
        self.import_products()
        self.assertEqual(self.variant_product(2001), existing, 'no duplicate product is created')
        self.assertEqual(self.env['product.product'].search_count([('default_code', '=', 'MUG-01')]), 1)

    def test_matches_existing_product_by_barcode(self):
        existing = self.env['product.product'].create({'name': 'Mug', 'barcode': '5901234123457'})
        self.add_simple(sku=False, barcode='5901234123457')
        self.import_products()
        self.assertEqual(self.variant_product(2001), existing)

    def test_service_when_no_shipping(self):
        self.add_simple(pid=300, vid=3001, sku='APPT-01', price=40.0, requires_shipping=False, tracked=False,
                        title='Hat bar appointment')
        self.import_products()
        self.assertEqual(self.variant_product(3001).type, 'service')

    def test_metafields_and_cost(self):
        self.store.metafield_keys = 'custom.franchise_cost, custom.material'
        node = F.product(400, 'Beanie', [F.variant(4001, 'BEA-01', 30.0, cost=11.25,
                                                   metafields={'custom.franchise_cost': '12.00'})],
                         metafields={'custom.material': 'Wool'})
        self.fake.add_product(node)
        self.import_products()
        call = self.fake.ops('Products')[0]
        self.assertEqual(call[1]['metafieldKeys'], ['custom.franchise_cost', 'custom.material'])
        vb = self.env['shopify.variant.binding'].search([('shopify_id', '=', 'gid://shopify/ProductVariant/4001')])
        self.assertEqual(vb.metafield_value('custom.franchise_cost'), '12.00')
        self.assertEqual(vb.metafield_value('custom.material'), 'Wool', 'falls back to the product metafield')
        self.assertAlmostEqual(vb.product_id.standard_price, 11.25)
        self.assertEqual(json.loads(vb.product_binding_id.metafields), {'custom.material': 'Wool'})

    def test_sync_now_reports_changes(self):
        node = self.add_simple()
        self.import_products()
        node['variants']['nodes'][0]['inventoryItem']['unitCost'] = {'amount': '16.00'}
        node['variants']['nodes'][0]['price'] = '14.00'
        product = self.variant_product(2001)
        result = product.product_tmpl_id.action_shopify_sync_now()
        message = result['params']['message']
        self.assertIn('cost', message)
        self.assertIn('16.00', message)
        self.assertIn('price 12.00 -> 14.00', message)
        self.assertAlmostEqual(product.standard_price, 16.0)
        again = product.product_tmpl_id.action_shopify_sync_now()
        self.assertIn('up to date', again['params']['message'])

    def test_barcode_taken_is_not_overwritten(self):
        mine = self.env['product.product'].create({'name': 'Mug', 'default_code': 'MUG-02'})
        self.env['product.product'].create({'name': 'Other', 'barcode': '7622210449283'})
        self.add_simple(sku='MUG-02', barcode='7622210449283')
        jobs = self.import_products()
        self.assertEqual(jobs.state, 'done')
        self.assertEqual(self.variant_product(2001), mine, 'matched by SKU first')
        self.assertFalse(mine.barcode)
        self.assertIn('already used', jobs.note)

    def test_export_new_product(self):
        attr = self.env['product.attribute'].create({'name': 'Size', 'value_ids': [(0, 0, {'name': 'S'}), (0, 0, {'name': 'L'})]})
        tmpl = self.env['product.template'].create({
            'name': 'Odoo Tote', 'list_price': 19.0, 'type': 'consu', 'is_storable': True, 'weight': 0.3,
            'attribute_line_ids': [(0, 0, {'attribute_id': attr.id, 'value_ids': [(6, 0, attr.value_ids.ids)]})],
        })
        for p in tmpl.product_variant_ids:
            p.default_code = 'TOTE-' + p.product_template_attribute_value_ids.name
        wizard = self.env['shopify.export.wizard'].create({'store_id': self.store.id, 'product_tmpl_ids': [(6, 0, tmpl.ids)]})
        wizard.action_export()
        sent = self.fake.ops('ProductSet')[0][1]['input']
        self.assertEqual(sent['status'], 'DRAFT')
        self.assertEqual(sent['productOptions'][0]['name'], 'Size')
        self.assertEqual(len(sent['variants']), 2)
        self.assertEqual(sent['variants'][0]['inventoryItem']['measurement']['weight']['unit'], 'KILOGRAMS')
        binding = tmpl.shopify_binding_ids
        self.assertEqual(len(binding.variant_ids), 2)
        self.assertEqual(set(binding.variant_ids.mapped('sku')), {'TOTE-S', 'TOTE-L'})
        # second time: linked products are updated, not created again
        tmpl.list_price = 21.0
        wizard = self.env['shopify.export.wizard'].create({'store_id': self.store.id, 'product_tmpl_ids': [(6, 0, tmpl.ids)]})
        wizard.action_export()
        self.assertEqual(len(self.fake.ops('ProductSet')), 1)
        update = self.fake.ops('VariantsBulkUpdate')[0][1]
        self.assertEqual({v['price'] for v in update['variants']}, {21.0})
