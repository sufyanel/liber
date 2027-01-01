from odoo.exceptions import UserError
from odoo.tests import new_test_user, tagged

from .common import DoctorCase


@tagged('post_install', '-at_install')
class TestFixes(DoctorCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.stock_user = new_test_user(cls.env, 'doctor_user', groups='stock.group_stock_user',
                                       company_id=cls.company.id)
        cls.stock_manager = new_test_user(cls.env, 'doctor_manager', groups='stock.group_stock_manager',
                                          company_id=cls.company.id)

    def test_check_availability_fix(self):
        self.type_out.reservation_method = 'manual'
        self.set_stock(self.product, self.stock, 5)
        picking = self.picking(self.type_out, [(self.product, 3)])
        self.codes(picking)
        finding = self.finding(picking, 'not_enough_stock').with_user(self.stock_user)
        self.assertTrue(finding.fix_allowed)
        finding.action_apply_fix()
        self.assertEqual(picking.state, 'assigned')
        self.assertEqual(picking.doctor_status, 'ok')
        log = self.env['prisma.doctor.fix.log'].search([('picking_id', '=', picking.id)])
        self.assertEqual(log.result, 'done')
        self.assertEqual(log.user_id, self.stock_user)

    def test_manager_fix_hidden_from_user(self):
        self.set_stock(self.product, self.stock, 5)
        self.picking(self.type_out, [(self.product, 5)])
        second = self.picking(self.type_out, [(self.product, 2)])
        self.codes(second)
        finding = self.finding(second, 'not_enough_stock')
        self.assertFalse(finding.with_user(self.stock_user).fix_allowed)
        with self.assertRaises(UserError):
            finding.with_user(self.stock_user).action_apply_fix()
        self.assertTrue(finding.with_user(self.stock_manager).fix_allowed)

    def test_fix_group_can_be_changed(self):
        self.env.ref('prisma_inventory_doctor.fix_take_reservation').group_id = self.env.ref('stock.group_stock_user')
        self.set_stock(self.product, self.stock, 5)
        self.picking(self.type_out, [(self.product, 5)])
        second = self.picking(self.type_out, [(self.product, 2)])
        self.codes(second)
        self.assertTrue(self.finding(second, 'not_enough_stock').with_user(self.stock_user).fix_allowed)

    def test_take_reservation(self):
        self.set_stock(self.product, self.stock, 5)
        first = self.picking(self.type_out, [(self.product, 5)])
        urgent = self.picking(self.type_out, [(self.product, 2)])
        self.codes(urgent)
        self.finding(urgent, 'not_enough_stock').with_user(self.stock_manager).action_apply_fix()
        self.assertEqual(urgent.state, 'assigned')
        self.assertEqual(first.move_ids.quantity, 3, "The other transfer keeps what is left.")

    def test_take_from_location(self):
        other_wh = self.env['stock.warehouse'].create({'name': 'Doctor third', 'code': 'DOC3'})
        self.set_stock(self.product, other_wh.lot_stock_id, 4)
        picking = self.picking(self.type_out, [(self.product, 3)])
        self.codes(picking)
        finding = self.finding(picking, 'not_enough_stock')
        suggestion = finding.suggestion_ids.with_user(self.stock_manager)
        self.assertTrue(suggestion.can_take)
        action = suggestion.action_take_from_here()
        wizard = self.env[action['res_model']].with_user(self.stock_manager).with_context(action['context']).create({})
        wizard.action_confirm()
        self.assertEqual(picking.move_ids.location_id, other_wh.lot_stock_id)
        self.assertEqual(picking.state, 'assigned')

    def test_take_from_location_refuses_other_places(self):
        other_wh = self.env['stock.warehouse'].create({'name': 'Doctor fourth', 'code': 'DOC4'})
        self.set_stock(self.product, other_wh.lot_stock_id, 4)
        picking = self.picking(self.type_out, [(self.product, 3)])
        self.codes(picking)
        finding = self.finding(picking, 'not_enough_stock')
        wizard = self.env['prisma.doctor.fix.location'].with_user(self.stock_manager).create(
            {'finding_id': finding.id, 'location_id': self.customer.id})
        with self.assertRaises(UserError):
            wizard.action_confirm()

    def test_mark_picked(self):
        other = self.env['product.product'].create({'name': 'Doctor shelf unit', 'is_storable': True})
        self.set_stock(self.product, self.stock, 5)
        self.set_stock(other, self.stock, 5)
        picking = self.picking(self.type_out, [(self.product, 1), (other, 1)])
        picking.move_ids[0].picked = True
        self.codes(picking)
        self.finding(picking, 'partial_pick').with_user(self.stock_user).action_apply_fix()
        self.assertTrue(all(picking.move_ids.mapped('picked')))

    def test_unarchive(self):
        self.set_stock(self.product, self.stock, 5)
        picking = self.picking(self.type_out, [(self.product, 1)])
        self.product.action_archive()
        self.codes(picking)
        self.finding(picking, 'archived').with_user(self.stock_manager).action_apply_fix()
        self.assertTrue(self.product.active)

    def test_open_lines_returns_screen(self):
        self.set_stock(self.lot_product, self.stock, 5, lot=self.env['stock.lot'].create(
            {'name': 'LOT-OPEN', 'product_id': self.lot_product.id}))
        picking = self.picking(self.type_out, [(self.lot_product, 2)])
        picking.move_ids.move_line_ids.lot_id = False
        self.codes(picking)
        finding = self.finding(picking, 'lot_missing')
        self.assertEqual(finding.fix_id.code, 'open_lines', "Deliveries take existing lots: the lines are opened.")
        action = finding.with_user(self.stock_user).action_apply_fix()
        self.assertEqual(action.get('res_model'), 'stock.move')

    def test_receipt_numbers_are_generated(self):
        picking = self.picking(self.type_in, [(self.lot_product, 5)])
        picking.move_ids.picked = True
        self.codes(picking)
        finding = self.finding(picking, 'lot_missing')
        self.assertEqual(finding.fix_id.code, 'generate_lots')
        finding.with_user(self.stock_user).action_apply_fix()
        self.assertTrue(all(line.lot_name or line.lot_id for line in picking.move_line_ids))
        self.assertNotIn('lot_missing', self.codes(picking))
        picking.button_validate()
        self.assertEqual(picking.state, 'done')

    def test_switched_off_fix_is_not_offered(self):
        self.env.ref('prisma_inventory_doctor.fix_check_availability').active = False
        self.type_out.reservation_method = 'manual'
        self.set_stock(self.product, self.stock, 5)
        picking = self.picking(self.type_out, [(self.product, 3)])
        self.codes(picking)
        self.assertFalse(self.finding(picking, 'not_enough_stock').fix_id)

    def test_fix_button_offers_other_location(self):
        other_wh = self.env['stock.warehouse'].create({'name': 'Doctor fifth', 'code': 'DOC5'})
        self.set_stock(self.product, other_wh.lot_stock_id, 9)
        picking = self.picking(self.type_out, [(self.product, 3)])
        self.codes(picking)
        finding = self.finding(picking, 'not_enough_stock')
        self.assertEqual(finding.fix_id.code, 'take_from_location')
        self.assertIn(other_wh.lot_stock_id.display_name, finding.facts)
        action = finding.with_user(self.stock_manager).action_apply_fix()
        self.assertEqual(action['res_model'], 'prisma.doctor.fix.location')
        self.assertEqual(action['context']['default_location_id'], other_wh.lot_stock_id.id)
        self.assertFalse(self.env['prisma.doctor.fix.log'].search([('picking_id', '=', picking.id)]),
                         "Opening the wizard changes nothing, so nothing is logged yet.")
