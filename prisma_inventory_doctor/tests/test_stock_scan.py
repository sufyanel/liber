from odoo import fields
from odoo.tests import new_test_user, tagged

from .common import DoctorCase


@tagged('post_install', '-at_install')
class TestStockScan(DoctorCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.manager = new_test_user(cls.env, 'doctor_scan_manager', groups='stock.group_stock_manager',
                                    company_id=cls.company.id)

    def stock_findings(self, code):
        self.engine.scan_stock(self.company)
        return self.env['prisma.doctor.finding'].search([
            ('scope', '=', 'stock'), ('state', '=', 'open'), ('check_id.code', '=', code),
            ('product_id', 'in', (self.product | self.lot_product | self.serial_product).ids)])

    def test_reservation_mismatch_found_and_repaired(self):
        self.set_stock(self.product, self.stock, 10)
        picking = self.picking(self.type_out, [(self.product, 4)])
        self.assertEqual(picking.state, 'assigned')
        quant = self.env['stock.quant']._gather(self.product, self.stock)
        self.env.flush_all()
        self.env.cr.execute("UPDATE stock_quant SET reserved_quantity = 9 WHERE id IN %s", (tuple(quant.ids),))
        self.env.invalidate_all()
        finding = self.stock_findings('reservation_mismatch')
        self.assertEqual(len(finding), 1)
        self.assertIn('9', finding.message)
        finding.with_user(self.manager).action_apply_fix()
        self.env.invalidate_all()
        self.assertEqual(sum(quant.mapped('reserved_quantity')), 4)
        self.assertFalse(self.stock_findings('reservation_mismatch'))
        picking.button_validate()
        self.assertEqual(picking.state, 'done')

    def test_reservation_without_stock_is_released_and_reserved_again(self):
        self.set_stock(self.product, self.stock, 3)
        picking = self.picking(self.type_out, [(self.product, 3)])
        quant = self.env['stock.quant']._gather(self.product, self.stock)
        # The stock vanished behind Odoo's back, the line still reserves it.
        self.env.flush_all()
        self.env.cr.execute("UPDATE stock_quant SET quantity = 1 WHERE id IN %s", (tuple(quant.ids),))
        self.env.invalidate_all()
        finding = self.stock_findings('reservation_mismatch')
        self.assertTrue(finding)
        finding.with_user(self.manager).action_apply_fix()
        self.env.invalidate_all()
        self.assertEqual(picking.move_ids.quantity, 1)
        self.assertEqual(sum(quant.mapped('reserved_quantity')), 1)

    def test_reservation_on_closed_transfer(self):
        self.set_stock(self.product, self.stock, 5)
        picking = self.picking(self.type_out, [(self.product, 2)])
        self.env.flush_all()
        self.env.cr.execute("UPDATE stock_picking SET state = 'cancel' WHERE id = %s", (picking.id,))
        self.env.invalidate_all()
        finding = self.stock_findings('reservation_on_closed')
        self.assertTrue(finding)
        finding.with_user(self.manager).action_apply_fix()
        self.env.invalidate_all()
        quant = self.env['stock.quant']._gather(self.product, self.stock)
        self.assertEqual(sum(quant.mapped('reserved_quantity')), 0)

    def test_negative_quant(self):
        self.set_stock(self.product, self.stock, -2)
        finding = self.stock_findings('negative_quant')
        self.assertTrue(finding)
        self.assertEqual(finding.fix_id.code, 'request_count')
        finding.action_apply_fix()
        quant = self.env['stock.quant']._gather(self.product, self.stock)
        self.assertTrue(quant.filtered(lambda q: q.inventory_date == fields.Date.context_today(q)),
                        "The count is requested for today in Physical Inventory.")
        self.assertEqual(finding.state, 'open', "A requested count is a treatment: the problem stays open.")

    def test_tracked_without_lot(self):
        self.set_stock(self.lot_product, self.stock, 3)
        self.assertTrue(self.stock_findings('tracked_without_lot'))

    def test_serial_in_two_places(self):
        lot = self.env['stock.lot'].create({'name': 'SN-TWICE', 'product_id': self.serial_product.id})
        self.set_stock(self.serial_product, self.stock, 1, lot=lot)
        self.set_stock(self.serial_product, self.shelf, 1, lot=lot)
        self.assertTrue(self.stock_findings('serial_multiple'))

    def test_quant_in_view(self):
        view = self.env['stock.location'].create({'name': 'Doctor view 2', 'usage': 'view', 'location_id': self.stock.id})
        quant = self.env['stock.quant'].sudo().create(
            {'product_id': self.product.id, 'location_id': self.shelf.id, 'quantity': 1})
        self.env.flush_all()
        self.env.cr.execute("UPDATE stock_quant SET location_id = %s WHERE id = %s", (view.id, quant.id))
        self.env.invalidate_all()
        self.assertTrue(self.stock_findings('quant_in_view'))

    def test_scan_marks_fixed_problems_solved(self):
        self.set_stock(self.product, self.stock, -2)
        finding = self.stock_findings('negative_quant')
        self.set_stock(self.product, self.stock, 2)
        self.stock_findings('negative_quant')
        self.assertEqual(finding.state, 'solved')

    def test_scheduled_scan_and_alert(self):
        self.env['ir.config_parameter'].sudo().set_str('prisma_inventory_doctor.alert_level', 'all')
        picking = self.picking(self.type_out, [], confirm=False)
        picking.user_id = self.manager
        self.env['stock.picking']._cron_doctor_scan()
        self.assertEqual(picking.doctor_status, 'blocked')
        self.assertTrue(picking.activity_ids.filtered(lambda a: 'Inventory Doctor' in (a.summary or '')))
        self.env['stock.picking']._cron_doctor_scan()
        self.assertEqual(len(picking.activity_ids.filtered(lambda a: 'Inventory Doctor' in (a.summary or ''))), 1,
                         "A second scan must not add a second activity.")
