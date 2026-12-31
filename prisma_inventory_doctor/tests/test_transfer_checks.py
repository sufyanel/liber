from unittest.mock import patch

from odoo.exceptions import UserError
from odoo import fields
from odoo.tests import tagged

from .common import DoctorCase


@tagged('post_install', '-at_install')
class TestTransferChecks(DoctorCase):

    def test_clean_transfer_has_no_blocker(self):
        self.set_stock(self.product, self.stock, 10)
        picking = self.picking(self.type_out, [(self.product, 4)])
        self.assertEqual(picking.state, 'assigned')
        self.codes(picking, rehearse=True)
        self.assertEqual(picking.doctor_status, 'ok')
        self.assertFalse(picking.doctor_finding_ids)

    def test_empty_transfer(self):
        picking = self.picking(self.type_out, [], confirm=False)
        self.assertIn('empty_transfer', self.codes(picking))
        self.assertEqual(picking.doctor_status, 'blocked')

    def test_nothing_reserved_but_stock_free(self):
        self.type_out.reservation_method = 'manual'
        self.set_stock(self.product, self.stock, 5)
        picking = self.picking(self.type_out, [(self.product, 3)])
        codes = self.codes(picking)
        self.assertNotIn('no_quantity', codes, "The availability finding already explains the zero lines.")
        self.assertIn('not_enough_stock', codes)
        not_reserved = self.finding(picking, 'not_enough_stock')
        self.assertEqual(not_reserved.verdict, 'free_now')
        self.assertIn('manual', not_reserved.cause)
        self.assertIn('5 Units on hand', not_reserved.facts)
        self.assertIn('zero quantity', not_reserved.impact)
        self.assertIn('Check Availability', not_reserved.action_text)
        self.assertEqual(not_reserved.fix_id.code, 'check_availability')
        self.assertEqual(set(not_reserved.ledger_ids.mapped('kind')), {'this', 'on_hand', 'free'})

    def test_nothing_in_stock_points_elsewhere(self):
        other_wh = self.env['stock.warehouse'].create({'name': 'Doctor second', 'code': 'DOC2'})
        self.set_stock(self.product, other_wh.lot_stock_id, 7)
        picking = self.picking(self.type_out, [(self.product, 3)])
        self.codes(picking)
        not_reserved = self.finding(picking, 'not_enough_stock')
        self.assertEqual(not_reserved.verdict, 'elsewhere')
        self.assertNotEqual(not_reserved.fix_id.code, 'check_availability',
                            "Check availability must not be offered when nothing is free.")
        self.assertIn(other_wh.lot_stock_id.display_name, not_reserved.facts)
        self.assertIn('only inside the source location', not_reserved.cause)
        suggestion = not_reserved.suggestion_ids
        self.assertEqual(suggestion.location_id, other_wh.lot_stock_id)
        self.assertEqual(suggestion.kind, 'company')
        self.assertEqual(suggestion.free_qty, 7)

    def test_stock_held_by_other_transfer(self):
        self.set_stock(self.product, self.stock, 5)
        first = self.picking(self.type_out, [(self.product, 5)])
        second = self.picking(self.type_out, [(self.product, 2)])
        self.assertEqual(first.state, 'assigned')
        self.codes(second)
        finding = self.finding(second, 'not_enough_stock')
        self.assertEqual(finding.verdict, 'held_by_earlier')
        self.assertIn(first, finding.related_picking_ids)
        self.assertIn('Ahead of this transfer', finding.facts)
        self.assertEqual(finding.ledger_ids.filtered(lambda l: l.kind == 'ahead').picking_id, first)
        self.assertEqual(finding.fix_id.code, 'take_reservation')

    def test_lot_missing_on_receipt(self):
        picking = self.picking(self.type_in, [(self.lot_product, 5)])
        picking.move_ids.picked = True
        self.assertIn('lot_missing', self.codes(picking))
        self.assertEqual(picking.doctor_status, 'blocked')

    def test_lot_missing_on_draft_receipt(self):
        picking = self.picking(self.type_in, [(self.lot_product, 5)], confirm=False)
        self.assertIn('lot_missing', self.codes(picking))

    def test_serial_quantity_and_duplicate(self):
        picking = self.picking(self.type_in, [(self.serial_product, 3)])
        move = picking.move_ids
        move.move_line_ids.unlink()
        self.env['stock.move.line'].create([
            {'move_id': move.id, 'picking_id': picking.id, 'product_id': self.serial_product.id,
             'location_id': self.supplier.id, 'location_dest_id': self.stock.id, 'quantity': qty, 'lot_name': name}
            for qty, name in ((2, 'SN-A'), (1, 'SN-B'), (1, 'SN-B'))])
        codes = self.codes(picking)
        self.assertIn('serial_quantity', codes)
        self.assertIn('serial_duplicate', codes)

    def test_serial_already_in_stock(self):
        lot = self.env['stock.lot'].create({'name': 'SN-OLD', 'product_id': self.serial_product.id})
        self.set_stock(self.serial_product, self.stock, 1, lot=lot)
        picking = self.picking(self.type_in, [(self.serial_product, 1)])
        picking.move_ids.move_line_ids.write({'lot_name': 'SN-OLD', 'quantity': 1})
        self.assertIn('serial_duplicate', self.codes(picking))
        finding = self.finding(picking, 'serial_duplicate')
        self.assertIn('already in stock', finding.message)

    def test_lot_of_other_product(self):
        other = self.env['stock.lot'].create({'name': 'L-OTHER', 'product_id': self.serial_product.id})
        picking = self.picking(self.type_in, [(self.lot_product, 2)])
        line = picking.move_ids.move_line_ids
        self.env.flush_all()
        self.env.cr.execute("UPDATE stock_move_line SET lot_id = %s WHERE id = %s", (other.id, line.id))
        self.env.invalidate_all()
        self.assertIn('lot_wrong_product', self.codes(picking))

    def test_new_lot_not_allowed(self):
        self.type_out.write({'use_create_lots': False, 'use_existing_lots': True})
        lot = self.env['stock.lot'].create({'name': 'L1', 'product_id': self.lot_product.id})
        self.set_stock(self.lot_product, self.stock, 5, lot=lot)
        picking = self.picking(self.type_out, [(self.lot_product, 2)])
        picking.move_ids.move_line_ids.write({'lot_id': False, 'lot_name': 'BRAND-NEW'})
        self.assertIn('lot_create_not_allowed', self.codes(picking))

    def test_view_location_on_line(self):
        view = self.env['stock.location'].create({'name': 'Doctor view', 'usage': 'view', 'location_id': self.stock.id})
        picking = self.picking(self.type_in, [(self.product, 2)])
        self.env.flush_all()
        self.env.cr.execute("UPDATE stock_move_line SET location_dest_id = %s WHERE picking_id = %s",
                            (view.id, picking.id))
        self.env.invalidate_all()
        self.assertIn('view_location', self.codes(picking))

    def test_waiting_for_earlier_step(self):
        self.set_stock(self.product, self.stock, 5)
        pick = self.picking(self.type_int, [(self.product, 2)], src=self.stock, dest=self.shelf, confirm=False)
        ship = self.picking(self.type_out, [(self.product, 2)], src=self.shelf, confirm=False)
        ship.move_ids.write({'move_orig_ids': [(6, 0, pick.move_ids.ids)], 'procure_method': 'make_to_order'})
        pick.action_confirm()
        ship.action_confirm()
        self.assertEqual(ship.state, 'waiting')
        self.assertIn('waiting_other', self.codes(ship))
        finding = self.finding(ship, 'waiting_other')
        self.assertEqual(finding.related_picking_ids, pick)
        self.assertEqual(finding.fix_id.code, 'open_previous')
        self.assertNotIn('not_enough_stock', self.codes(ship), "Waiting moves are not reported as missing stock.")

    def test_rounding_after_precision_change(self):
        self.set_stock(self.product, self.stock, 10)
        picking = self.picking(self.type_out, [(self.product, 1.5)])
        precision = self.env.ref('uom.decimal_product_uom')
        precision.digits = 0
        self.assertIn('uom_rounding', self.codes(picking))

    def test_over_demand_and_partial_pick(self):
        self.set_stock(self.product, self.stock, 10)
        picking = self.picking(self.type_out, [(self.product, 2)])
        picking.move_ids.quantity = 3
        self.assertIn('over_demand', self.codes(picking))
        other = self.env['product.product'].create({'name': 'Doctor desk', 'is_storable': True})
        self.set_stock(other, self.stock, 5)
        two = self.picking(self.type_out, [(self.product, 1), (other, 1)])
        two.move_ids[0].picked = True
        self.assertIn('partial_pick', self.codes(two))

    def test_archived_product(self):
        self.set_stock(self.product, self.stock, 5)
        picking = self.picking(self.type_out, [(self.product, 1)])
        self.product.action_archive()
        self.assertIn('archived', self.codes(picking))

    def test_consumable_is_noted(self):
        supply = self.env['product.product'].create({'name': 'Doctor tape', 'type': 'consu', 'is_storable': False})
        picking = self.picking(self.type_out, [(supply, 1)])
        self.assertIn('not_storable', self.codes(picking))

    def test_negative_result(self):
        picking = self.picking(self.type_out, [(self.product, 2)])
        picking.move_ids.write({'quantity': 2, 'picked': True})
        self.assertIn('negative_result', self.codes(picking))

    def test_rehearsal_rolls_back(self):
        self.set_stock(self.product, self.stock, 5)
        picking = self.picking(self.type_out, [(self.product, 2)])
        outcome = self.engine._rehearse(picking)
        self.assertEqual(outcome['status'], 'ok')
        self.assertEqual(picking.state, 'assigned')
        self.assertEqual(self.product.with_context(location=self.stock.id).qty_available, 5)
        self.assertFalse(self.env['stock.move'].search([('picking_id', '=', picking.id), ('state', '=', 'done')]))

    def test_rehearsal_catches_unexpected_error(self):
        self.set_stock(self.product, self.stock, 5)
        picking = self.picking(self.type_out, [(self.product, 2)])
        picking_class = type(self.env['stock.picking'])
        with patch.object(picking_class, '_action_done', side_effect=UserError("Custom rule says no")):
            self.codes(picking, rehearse=True)
        finding = self.finding(picking, 'rehearsal')
        self.assertTrue(finding)
        self.assertIn('Custom rule says no', finding.message)
        self.assertEqual(picking.doctor_status, 'blocked')
        self.assertEqual(picking.state, 'assigned')

    def test_rehearsal_waits_for_unknown_apps(self):
        self.set_stock(self.product, self.stock, 5)
        picking = self.picking(self.type_out, [(self.product, 2)])
        with patch.object(type(self.engine), '_rehearsal_watch_modules', return_value=['some_connector']):
            outcome = self.engine._rehearse(picking)
            self.assertEqual(outcome['status'], 'skipped')
            self.env['ir.config_parameter'].sudo().set_str('prisma_inventory_doctor.rehearsal_allowed', 'some_connector')
            self.assertEqual(self.engine._rehearse(picking)['status'], 'ok')

    def test_ignored_finding_stays_ignored(self):
        picking = self.picking(self.type_out, [], confirm=False)
        self.codes(picking)
        finding = self.finding(picking, 'empty_transfer')
        finding.action_ignore()
        self.codes(picking)
        self.assertFalse(self.finding(picking, 'empty_transfer'))
        self.assertEqual(finding.state, 'ignored')

    def test_finding_is_refreshed_not_duplicated(self):
        picking = self.picking(self.type_out, [], confirm=False)
        self.codes(picking)
        first = self.finding(picking, 'empty_transfer')
        self.codes(picking)
        self.assertEqual(self.finding(picking, 'empty_transfer'), first)

    def test_solved_when_problem_disappears(self):
        self.type_out.reservation_method = 'manual'
        self.set_stock(self.product, self.stock, 5)
        picking = self.picking(self.type_out, [(self.product, 3)])
        self.codes(picking)
        finding = self.finding(picking, 'not_enough_stock')
        picking.action_assign()
        self.codes(picking)
        self.assertEqual(finding.state, 'solved')
        self.assertEqual(picking.doctor_status, 'ok')

    def test_switched_off_check_does_not_run(self):
        self.env.ref('prisma_inventory_doctor.check_empty_transfer').active = False
        picking = self.picking(self.type_out, [], confirm=False)
        self.assertNotIn('empty_transfer', self.codes(picking))

    def test_ignored_operation_type(self):
        self.env['ir.config_parameter'].sudo().set_str(
            'prisma_inventory_doctor.ignored_type_ids', str(self.type_out.id))
        picking = self.picking(self.type_out, [], confirm=False)
        self.assertFalse(self.codes(picking))
        self.assertEqual(picking.doctor_status, 'ok')

    def test_severity_can_be_changed(self):
        self.env.ref('prisma_inventory_doctor.check_empty_transfer').severity = 'info'
        picking = self.picking(self.type_out, [], confirm=False)
        self.codes(picking)
        self.assertEqual(picking.doctor_status, 'info')

    def test_validation_error_points_to_diagnose(self):
        picking = self.picking(self.type_out, [], confirm=False)
        with self.assertRaisesRegex(UserError, 'Diagnose'):
            picking.button_validate()
        self.env['ir.config_parameter'].sudo().set_bool('prisma_inventory_doctor.error_hint', False)
        with self.assertRaises(UserError) as caught:
            picking.button_validate()
        self.assertNotIn('Diagnose', str(caught.exception))

    def test_story_and_banner(self):
        self.type_out.reservation_method = 'manual'
        self.set_stock(self.product, self.stock, 5)
        picking = self.picking(self.type_out, [(self.product, 3)])
        self.codes(picking)
        self.assertTrue(picking.doctor_show_banner)
        self.assertIn('Not reserved', picking.doctor_banner_html)
        self.assertIn('Backorder rule', picking.doctor_story)

    def test_automation_rules_are_listed(self):
        if 'base.automation' not in self.env:
            self.skipTest("Automation rules app is not installed")
        self.env['base.automation'].create({
            'name': 'Doctor automation', 'model_id': self.env['ir.model']._get_id('stock.picking'),
            'trigger': 'on_write'})
        picking = self.picking(self.type_out, [], confirm=False)
        self.assertIn('automations', self.codes(picking))


    # -- conclusions of the availability check -----------------------------
    def test_verdict_held_by_later_transfer(self):
        """A later, less urgent delivery reserved first: the stock should go to the earlier one."""
        self.set_stock(self.product, self.stock, 4)
        later = self.picking(self.type_out, [(self.product, 4)])
        later.move_ids.date = fields.Datetime.add(fields.Datetime.now(), days=10)
        self.assertEqual(later.state, 'assigned')
        urgent = self.picking(self.type_out, [(self.product, 4)])
        urgent.move_ids.write({'date': fields.Datetime.now(), 'priority': '1'})
        self.codes(urgent)
        finding = self.finding(urgent, 'not_enough_stock')
        self.assertEqual(finding.verdict, 'held_by_later')
        self.assertEqual(finding.related_picking_ids, later)
        self.assertIn('Behind this transfer', finding.facts)
        self.assertIn('first come', finding.cause)
        self.assertEqual(finding.fix_id.code, 'take_reservation')
        self.engine._apply_fix(finding)
        self.assertEqual(urgent.move_ids.quantity, 4)
        self.assertEqual(later.move_ids.quantity, 0)

    def test_verdict_incoming_and_late(self):
        receipt = self.picking(self.type_in, [(self.product, 10)])
        receipt.scheduled_date = receipt.move_ids.date = fields.Datetime.add(fields.Datetime.now(), days=3)
        picking = self.picking(self.type_out, [(self.product, 2)])
        picking.move_ids.date = fields.Datetime.add(fields.Datetime.now(), days=7)
        self.codes(picking)
        finding = self.finding(picking, 'not_enough_stock')
        self.assertEqual(finding.verdict, 'incoming')
        self.assertIn(receipt.name, finding.facts)
        self.assertEqual(finding.related_picking_ids, receipt)
        self.assertIn('incoming', finding.ledger_ids.mapped('kind'))
        picking.move_ids.date = fields.Datetime.add(fields.Datetime.now(), days=1)
        self.codes(picking)
        finding = self.finding(picking, 'not_enough_stock')
        self.assertEqual(finding.verdict, 'incoming_late')
        self.assertIn('after this transfer', finding.message)

    def test_verdict_short(self):
        picking = self.picking(self.type_out, [(self.product, 6)])
        self.codes(picking)
        finding = self.finding(picking, 'not_enough_stock')
        self.assertEqual(finding.verdict, 'short')
        self.assertIn('6 Units missing', finding.message)
        self.assertIn('Nothing is on the way', finding.facts)
        self.assertIn('no reordering rule', finding.cause)
        self.env['stock.warehouse.orderpoint'].create({
            'product_id': self.product.id, 'location_id': self.stock.id, 'warehouse_id': self.warehouse.id,
            'product_min_qty': 2, 'product_max_qty': 10, 'trigger': 'manual'})
        self.codes(picking)
        self.assertIn('reordering rule on', self.finding(picking, 'not_enough_stock').cause)

    def test_partly_reserved_explains_the_backorder(self):
        self.set_stock(self.product, self.stock, 2)
        picking = self.picking(self.type_out, [(self.product, 5)])
        self.codes(picking)
        finding = self.finding(picking, 'not_enough_stock')
        self.assertIn('Reserved for it: 2 Units', finding.facts)
        self.assertIn('backorder', finding.impact)

    def test_no_quantity_alone_when_nothing_explains_it(self):
        receipt = self.picking(self.type_in, [(self.product, 3)])
        receipt.move_ids.quantity = 0
        codes = self.codes(receipt)
        self.assertIn('no_quantity', codes)
        self.assertTrue(self.finding(receipt, 'no_quantity').cause)

    def test_every_finding_has_its_reasoning(self):
        picking = self.picking(self.type_in, [(self.lot_product, 5)])
        picking.move_ids.picked = True
        self.codes(picking)
        for finding in picking.doctor_finding_ids:
            self.assertTrue(finding.cause and finding.impact and finding.action_text, finding.check_id.code)

    def test_draft_noted_only_when_overdue(self):
        picking = self.picking(self.type_out, [(self.product, 1)], confirm=False)
        picking.scheduled_date = fields.Datetime.add(fields.Datetime.now(), days=2)
        self.assertNotIn('draft', self.codes(picking))
        picking.scheduled_date = fields.Datetime.subtract(fields.Datetime.now(), days=2)
        self.assertIn('draft', self.codes(picking))

    def test_automation_named_only_when_its_filter_matches(self):
        if 'base.automation' not in self.env:
            self.skipTest('Automation rules are not installed')
        self.env['base.automation'].create({
            'name': 'Doctor receipts only', 'model_id': self.env['ir.model']._get_id('stock.picking'),
            'trigger': 'on_write', 'filter_domain': "[('picking_type_code', '=', 'incoming')]"})
        delivery = self.picking(self.type_out, [(self.product, 1)])
        self.assertNotIn('automations', self.codes(delivery))
        receipt = self.picking(self.type_in, [(self.product, 1)])
        self.assertIn('automations', self.codes(receipt))
        self.assertIn('Doctor receipts only', self.finding(receipt, 'automations').facts)

    def test_verdict_overdue_receipt(self):
        receipt = self.picking(self.type_in, [(self.product, 10)])
        receipt.scheduled_date = receipt.move_ids.date = fields.Datetime.subtract(fields.Datetime.now(), days=2)
        picking = self.picking(self.type_out, [(self.product, 2)])
        self.codes(picking)
        finding = self.finding(picking, 'not_enough_stock')
        self.assertEqual(finding.verdict, 'incoming_late')
        self.assertIn('has not arrived', finding.message)
        self.assertIn('Chase %s' % receipt.name, finding.action_text)
