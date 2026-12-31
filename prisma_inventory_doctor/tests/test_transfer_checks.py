from unittest.mock import patch

from odoo.exceptions import UserError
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
        self.assertIn('no_quantity', codes)
        self.assertIn('not_enough_stock', codes)
        not_reserved = self.finding(picking, 'not_enough_stock')
        self.assertIn('manual', not_reserved.message)
        self.assertEqual(not_reserved.fix_id.code, 'check_availability')

    def test_nothing_in_stock_points_elsewhere(self):
        other_wh = self.env['stock.warehouse'].create({'name': 'Doctor second', 'code': 'DOC2'})
        self.set_stock(self.product, other_wh.lot_stock_id, 7)
        picking = self.picking(self.type_out, [(self.product, 3)])
        self.codes(picking)
        not_reserved = self.finding(picking, 'not_enough_stock')
        self.assertTrue(not_reserved)
        self.assertEqual(self.finding(picking, 'no_quantity').fix_id.code, 'open_lines',
                         "Check availability must not be offered when nothing is free.")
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
        self.assertIn(first, finding.related_picking_ids)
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
        finding = self.finding(picking, 'no_quantity')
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
