from datetime import timedelta

from odoo import fields
from odoo.tests import tagged

from .common import DoctorCase


@tagged('post_install', '-at_install')
class TestAnalytics(DoctorCase):
    """Accuracy, availability, replenishment and aging figures."""

    def count(self, product, location, qty):
        quant = self.env['stock.quant'].with_context(inventory_mode=True).search(
            [('product_id', '=', product.id), ('location_id', '=', location.id)], limit=1)
        if not quant:
            quant = self.env['stock.quant'].with_context(inventory_mode=True).create(
                {'product_id': product.id, 'location_id': location.id, 'inventory_quantity': qty})
        quant.inventory_quantity = qty
        quant.action_apply_inventory()

    def area(self, scope, code, **domain):
        self.engine.scan_areas(self.company, areas=(scope,))
        search = [('state', '=', 'open'), ('check_id.code', '=', code)] + [(k, '=', v) for k, v in domain.items()]
        return self.env['prisma.doctor.finding'].search(search)

    def ship(self, product, qty, done_qty):
        picking = self.picking(self.type_out, [(product, qty)])
        picking.move_ids.quantity = done_qty
        picking.move_ids.picked = True
        picking.with_context(skip_backorder=False).button_validate()
        wizard = self.env['stock.backorder.confirmation'].with_context(
            button_validate_picking_ids=picking.ids, default_pick_ids=[(4, picking.id)]).create({})
        if done_qty < qty:
            wizard.process()
        return picking

    def test_repeated_count_corrections_and_accuracy(self):
        product = self.env['product.product'].create({'name': 'Doctor bolt', 'is_storable': True, 'standard_price': 2})
        self.count(product, self.stock, 10)   # opening count
        self.count(product, self.stock, 8)    # correction
        self.count(product, self.stock, 8)    # matched
        self.count(product, self.stock, 7)    # correction
        finding = self.area('product', 'count_variance', product_id=product.id)
        self.assertTrue(finding)
        self.assertIn('2 times', finding.message)
        kpis = self.engine.with_context(prisma_doctor_stats_cache={})._kpis(self.company)
        self.assertIsNotNone(kpis['accuracy'])
        self.assertGreater(kpis['shrink'], 0)

    def test_opening_count_is_not_a_large_correction(self):
        product = self.env['product.product'].create({'name': 'Doctor nut', 'is_storable': True})
        self.count(product, self.stock, 50)
        self.assertFalse(self.area('product', 'large_adjustment', product_id=product.id))
        self.count(product, self.stock, 20)
        self.assertTrue(self.area('product', 'large_adjustment', product_id=product.id))

    def test_dead_and_moving_stock(self):
        product = self.env['product.product'].create({'name': 'Doctor old lamp', 'is_storable': True,
                                                      'standard_price': 5})
        self.count(product, self.stock, 6)
        self.assertFalse(self.area('product', 'dead_stock', product_id=product.id), "New stock is not dead.")
        self.env.flush_all()
        old = fields.Datetime.now() - timedelta(days=400)
        self.env.cr.execute("UPDATE stock_move SET date = %s WHERE product_id = %s", (old, product.id))
        self.env.invalidate_all()
        finding = self.area('product', 'dead_stock', product_id=product.id)
        self.assertTrue(finding)
        self.assertIn('180 days', finding.message)
        self.engine.scan_everything(self.company)
        health = self.env['prisma.doctor.product.health'].search([('product_id', '=', product.id)])
        self.assertEqual(health.stock_class, 'dead')

    def test_incomplete_deliveries_and_fill_rate(self):
        self.count(self.product, self.stock, 10)
        self.ship(self.product, 5, 3)
        finding = self.area('order', 'short_shipped', product_id=self.product.id)
        self.assertTrue(finding)
        kpis = self.engine.with_context(prisma_doctor_stats_cache={})._kpis(self.company)
        self.assertLess(kpis['fill_rate'], 100)
        phantom = self.area('product', 'phantom_stock', product_id=self.product.id)
        self.assertTrue(phantom, "Stock on record while a delivery left part behind.")

    def test_vendor_late(self):
        vendor = self.env['res.partner'].create({'name': 'Doctor slow vendor'})
        for _i in range(2):
            receipt = self.picking(self.type_in, [(self.product, 2)])
            receipt.partner_id = vendor
            receipt.move_ids.quantity = 2
            receipt.move_ids.picked = True
            receipt.button_validate()
            self.env.flush_all()
            self.env.cr.execute("UPDATE stock_picking SET scheduled_date = %s WHERE id = %s",
                                (fields.Datetime.now() - timedelta(days=10), receipt.id))
        self.env.invalidate_all()
        finding = self.area('order', 'vendor_late', res_id=vendor.id)
        self.assertTrue(finding)
        self.assertIn('2 of 2', finding.message)

    def test_minimum_below_lead_time_use(self):
        self.count(self.product, self.stock, 100)
        self.ship(self.product, 90, 90)
        rule = self.env['stock.warehouse.orderpoint'].create({
            'product_id': self.product.id, 'location_id': self.stock.id, 'product_min_qty': 0.1,
            'product_max_qty': 1})
        rule.invalidate_recordset(['lead_days'])
        if not rule.lead_days:
            rule.rule_ids and rule.rule_ids[:1].write({'delay': 10})
            rule.invalidate_recordset(['lead_days'])
        if not rule.lead_days:
            self.skipTest("No lead time in this database.")
        finding = self.area('product', 'min_too_low', res_id=rule.id)
        self.assertTrue(finding)
