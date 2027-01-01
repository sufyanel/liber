from datetime import timedelta

from odoo import SUPERUSER_ID, fields
from odoo.tests import tagged

from .common import DoctorCase


@tagged('post_install', '-at_install')
class TestCheckup(DoctorCase):
    """Products, lots, locations, orders and setup: every item gets a checkup."""

    def area(self, area, code, **domain):
        self.engine.scan_areas(self.company, areas=(area,))
        search = [('scope', '=', area), ('state', '=', 'open'), ('check_id.code', '=', code)]
        search += [(k, '=', v) for k, v in domain.items()]
        return self.env['prisma.doctor.finding'].search(search)

    def assertReasoned(self, finding):
        self.assertTrue(finding, "The finding should exist.")
        for f in finding:
            for field in ('message', 'facts', 'cause', 'impact', 'action_text'):
                self.assertTrue(f[field], "%s has no %s" % (f.check_id.code, field))

    # Products and replenishment ---------------------------------------
    def test_shortage_for_confirmed_orders(self):
        self.set_stock(self.product, self.stock, 1)
        self.picking(self.type_out, [(self.product, 4)])
        finding = self.area('product', 'shortage', product_id=self.product.id)
        self.assertReasoned(finding)
        self.assertIn('3 Units short', finding.message)
        self.assertIn('no reordering rule', finding.cause)
        self.assertIn('forecast -3', finding.facts)

    def test_manual_rule_waiting_replaces_shortage(self):
        self.picking(self.type_out, [(self.product, 4)])
        rule = self.env['stock.warehouse.orderpoint'].create({
            'product_id': self.product.id, 'location_id': self.stock.id, 'trigger': 'manual',
            'product_min_qty': 2, 'product_max_qty': 10})
        self.assertFalse(self.area('product', 'shortage', product_id=self.product.id),
                         "The waiting rule already explains the shortage.")
        finding = self.area('product', 'order_waiting', product_id=self.product.id)
        self.assertReasoned(finding)
        self.assertEqual(finding.res_id, rule.id)
        self.assertIn('Manual', finding.cause)
        self.assertEqual(finding.fix_id.code, 'order_now', "A waiting manual rule is cured by ordering.")
        self.assertEqual(finding.action_open_record()['res_id'], rule.id)

    def test_rule_without_supply(self):
        rule = self.env['stock.warehouse.orderpoint'].create({
            'product_id': self.product.id, 'location_id': self.stock.id, 'product_min_qty': 2,
            'product_max_qty': 5, 'route_id': False})
        if not rule.show_supply_warning:
            self.skipTest("A route supplies the product in this database.")
        finding = self.area('product', 'no_supply', product_id=self.product.id)
        self.assertReasoned(finding)
        self.assertEqual(finding.res_model, 'stock.warehouse.orderpoint')

    def test_scheduler_failure_is_explained(self):
        warning = self.env.ref('mail.mail_activity_data_warning')
        self.product.product_tmpl_id.with_user(SUPERUSER_ID).activity_schedule(
            activity_type_id=warning.id,
            note='No rule has been found to replenish "Doctor chair" in "WH/Stock".\nVerify the routes '
                 'configuration on the product.')
        finding = self.area('product', 'replenish_failed', product_id=self.product.id)
        self.assertReasoned(finding)
        self.assertIn('routes', finding.cause)
        self.assertIn('No rule has been found', finding.facts)

    def test_archived_product_with_stock(self):
        self.set_stock(self.product, self.stock, 3)
        self.product.active = False
        finding = self.area('product', 'archived_stock', product_id=self.product.id)
        self.assertReasoned(finding)
        self.assertIn('3 Units', finding.message)

    def test_cost_zero(self):
        if 'stock_account' not in self.env['ir.module.module']._installed():
            self.skipTest("stock_account is not installed")
        self.product.standard_price = 0
        self.set_stock(self.product, self.stock, 3)
        finding = self.area('product', 'cost_zero', product_id=self.product.id)
        self.assertReasoned(finding)

    # Locations and counts ---------------------------------------------
    def test_count_overtaken_by_moves(self):
        self.set_stock(self.product, self.stock, 10)
        quant = self.env['stock.quant']._gather(self.product, self.stock)
        quant.inventory_quantity = 8
        self.env.flush_all()  # the count is saved before the stock moves, as in real use
        self.set_stock(self.product, self.stock, 2)
        self.env.invalidate_all()
        self.assertTrue(quant.is_outdated)
        finding = self.area('location', 'count_outdated', product_id=self.product.id)
        self.assertReasoned(finding)
        self.assertIn('Counted 8', finding.facts)

    def test_count_pending_and_overdue(self):
        self.set_stock(self.product, self.shelf, 10)
        quant = self.env['stock.quant']._gather(self.product, self.shelf)
        quant.inventory_quantity = 9
        quant.inventory_date = fields.Date.today() - timedelta(days=3)
        self.env.flush_all()
        self.env.cr.execute("UPDATE stock_quant SET write_date = now() - interval '9 days' WHERE id = %s",
                            (quant.id,))
        self.env.invalidate_all()
        self.assertReasoned(self.area('location', 'count_pending', location_id=self.shelf.id))
        self.assertReasoned(self.area('location', 'count_overdue', location_id=self.shelf.id))

    # Setup --------------------------------------------------------------
    def test_operation_type_without_lots(self):
        self.type_in.write({'use_create_lots': False, 'use_existing_lots': False})
        finding = self.area('setup', 'no_lots', res_id=self.type_in.id)
        self.assertReasoned(finding)

    def test_manual_reservation_explained(self):
        self.type_out.reservation_method = 'manual'
        self.assertReasoned(self.area('setup', 'manual_reservation', res_id=self.type_out.id))

    def test_rule_without_source(self):
        route = self.env['stock.route'].create({'name': 'Doctor route', 'product_selectable': True})
        rule = self.env['stock.rule'].create({
            'name': 'Doctor pull', 'route_id': route.id, 'action': 'pull', 'location_dest_id': self.stock.id,
            'picking_type_id': self.type_int.id, 'procure_method': 'make_to_stock'})
        rule.location_src_id = False
        finding = self.area('setup', 'rule_no_source', res_id=rule.id)
        self.assertReasoned(finding)

    # Lots and expiry ----------------------------------------------------
    def test_expired_lot_in_stock(self):
        if 'use_expiration_date' not in self.env['product.product']._fields:
            self.skipTest("product_expiry is not installed")
        self.lot_product.use_expiration_date = True
        lot = self.env['stock.lot'].create({
            'name': 'EXP1', 'product_id': self.lot_product.id,
            'expiration_date': fields.Datetime.now() - timedelta(days=2)})
        lot.removal_date = fields.Datetime.now() - timedelta(days=3)
        self.set_stock(self.lot_product, self.stock, 5, lot=lot)
        finding = self.area('lot', 'expired', lot_id=lot.id)
        self.assertReasoned(finding)
        # The availability analysis does not count expired stock as free.
        picking = self.picking(self.type_out, [(self.lot_product, 2)])
        self.codes(picking)
        not_reserved = self.finding(picking, 'not_enough_stock')
        self.assertNotEqual(not_reserved.verdict, 'free_now')
        self.assertIn('past its removal date', not_reserved.facts)

    # Orders ---------------------------------------------------------------
    def test_purchase_without_receipt(self):
        if 'purchase.order' not in self.env or 'move_ids' not in self.env['purchase.order.line']._fields:
            self.skipTest("purchase_stock is not installed")
        order = self.env['purchase.order'].create({'partner_id': self.partner.id, 'order_line': [
            (0, 0, {'product_id': self.product.id, 'product_qty': 5, 'price_unit': 10})]})
        order.button_confirm()
        order.picking_ids.action_cancel()
        finding = self.area('order', 'po_no_receipt', res_id=order.id)
        self.assertReasoned(finding)
        self.assertIn('0 of 5', finding.message)

    def test_sale_without_delivery(self):
        if 'sale.order' not in self.env or 'move_ids' not in self.env['sale.order.line']._fields:
            self.skipTest("sale_stock is not installed")
        order = self.env['sale.order'].create({'partner_id': self.partner.id, 'order_line': [
            (0, 0, {'product_id': self.product.id, 'product_uom_qty': 2})]})
        order.action_confirm()
        order.picking_ids.action_cancel()
        finding = self.area('order', 'so_no_delivery', res_id=order.id)
        self.assertReasoned(finding)

    def test_manufacturing_components_explained(self):
        if 'mrp.production' not in self.env:
            self.skipTest("mrp is not installed")
        finished = self.env['product.product'].create({'name': 'Doctor desk', 'is_storable': True})
        bom = self.env['mrp.bom'].create({'product_tmpl_id': finished.product_tmpl_id.id, 'product_qty': 1,
                                          'bom_line_ids': [(0, 0, {'product_id': self.product.id,
                                                                   'product_qty': 2})]})
        self.set_stock(self.product, self.warehouse.lot_stock_id, 2)
        holder = self.picking(self.type_out, [(self.product, 2)])
        self.assertEqual(holder.state, 'assigned')
        mo = self.env['mrp.production'].create({'product_id': finished.id, 'bom_id': bom.id, 'product_qty': 1})
        mo.action_confirm()
        finding = self.area('order', 'mo_components', res_id=mo.id)
        self.assertReasoned(finding)
        self.assertTrue(finding.verdict)
        self.assertIn(mo.name, finding.message)
        self.assertTrue(finding.ledger_ids)

    # Product checkup -----------------------------------------------------
    def test_every_product_gets_a_checkup(self):
        healthy = self.env['product.product'].create({'name': 'Doctor healthy', 'is_storable': True,
                                                      'standard_price': 10})
        # A real count, so the stock agrees with its move history.
        self.env['stock.quant'].with_context(inventory_mode=True).create({
            'product_id': healthy.id, 'location_id': self.stock.id, 'inventory_quantity': 4}).action_apply_inventory()
        self.picking(self.type_out, [(self.product, 4)])
        self.engine.scan_everything(self.company)
        Health = self.env['prisma.doctor.product.health']
        good = Health.search([('product_id', '=', healthy.id), ('company_id', '=', self.company.id)])
        self.assertEqual(good.status, 'ok', good.summary)
        self.assertIn('Healthy', good.summary)
        self.assertEqual(good.on_hand, 4)
        bad = Health.search([('product_id', '=', self.product.id), ('company_id', '=', self.company.id)])
        self.assertEqual(bad.status, 'warning')
        self.assertTrue(bad.finding_count)
        self.assertIn('Doctor chair', bad.summary)
        self.assertIn(('product_id', '=', self.product.id), bad.action_open_findings()['domain'])

    def test_ready_transfer_says_why(self):
        self.set_stock(self.product, self.stock, 10)
        picking = self.picking(self.type_out, [(self.product, 4)])
        self.codes(picking)
        self.assertIn('Ready', picking.doctor_summary)
        short = self.picking(self.type_out, [(self.product, 40)])
        self.codes(short)
        self.assertEqual(short.doctor_summary.split(' (and')[0], self.finding(short, 'not_enough_stock').message)

    def test_findings_solved_when_problem_goes(self):
        self.type_out.reservation_method = 'manual'
        finding = self.area('setup', 'manual_reservation', res_id=self.type_out.id)
        self.assertTrue(finding)
        self.type_out.reservation_method = 'at_confirm'
        self.engine.scan_areas(self.company, areas=('setup',))
        self.assertEqual(finding.state, 'solved')

    # Apps that stop validation ---------------------------------------------
    def test_quality_checks_to_do(self):
        if 'quality.point' not in self.env or 'check_ids' not in self.env['stock.picking']._fields:
            self.skipTest("quality_control is not installed")
        self.env['quality.point'].create({
            'title': 'Doctor inspection', 'picking_type_ids': [(4, self.type_in.id)],
            'product_ids': [(4, self.product.id)],
            'test_type_id': self.env.ref('quality_control.test_type_passfail').id})
        receipt = self.picking(self.type_in, [(self.product, 3)])
        self.assertTrue(receipt.check_ids)
        self.assertIn('quality_pending', self.codes(receipt))
        finding = self.finding(receipt, 'quality_pending')
        self.assertIn('Doctor inspection', finding.facts)
        self.assertIn('quality checks', finding.impact)
        receipt.check_ids.do_pass()
        self.assertNotIn('quality_pending', self.codes(receipt))

    def test_carrier_needs_weight(self):
        if 'delivery.carrier' not in self.env or 'carrier_id' not in self.env['stock.picking']._fields:
            self.skipTest("stock_delivery is not installed")
        service = self.env['product.product'].create({'name': 'Doctor shipping', 'type': 'service'})
        carrier = self.env['delivery.carrier'].create({
            'name': 'Doctor carrier', 'delivery_type': 'fixed', 'product_id': service.id})
        if carrier.integration_level != 'rate_and_ship':
            carrier.integration_level = 'rate_and_ship'
        self.type_out.print_label = True
        self.product.weight = 0
        self.set_stock(self.product, self.stock, 5)
        picking = self.picking(self.type_out, [(self.product, 2)])
        picking.carrier_id = carrier
        self.assertIn('carrier_no_weight', self.codes(picking))
        self.product.weight = 1.5
        self.assertNotIn('carrier_no_weight', self.codes(picking))

    def test_ready_transfer_on_missing_stock(self):
        self.set_stock(self.product, self.stock, 10)
        picking = self.picking(self.type_out, [(self.product, 6)])
        self.assertEqual(picking.state, 'assigned')
        quant = self.env['stock.quant']._gather(self.product, self.stock)
        self.env.flush_all()
        self.env.cr.execute("UPDATE stock_quant SET quantity = 2 WHERE id IN %s", (tuple(quant.ids),))
        self.env.invalidate_all()
        self.assertIn('phantom_reservation', self.codes(picking))
        finding = self.finding(picking, 'phantom_reservation')
        self.assertIn('only 2 is there', finding.message)
        self.assertEqual(finding.fix_id.code, 'repair_reservation')
        finding.action_apply_fix()
        self.assertNotIn('phantom_reservation', self.codes(picking))
