from datetime import timedelta

from odoo import fields
from odoo.tests import new_test_user, tagged

from .common import DoctorCase


@tagged('post_install', '-at_install')
class TestDoctor(DoctorCase):
    """The problem list: causes before symptoms, urgency, money at stake, cures and recurrence."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.manager = new_test_user(cls.env, 'doctor_boss', groups='stock.group_stock_manager',
                                    company_id=cls.company.id)
        cls.user = new_test_user(cls.env, 'doctor_picker', groups='stock.group_stock_user',
                                 company_id=cls.company.id)
        cls.Case = cls.env['prisma.doctor.case']

    def rebuild(self):
        self.Case._rebuild(self.company)

    def case_of(self, code, product=None):
        domain = [('state', '=', 'open'), ('check_id.code', '=', code), ('company_id', '=', self.company.id)]
        if product:
            domain.append(('product_id', '=', product.id))
        return self.Case.search(domain, limit=1)

    # Causes ---------------------------------------------------------------
    def test_blocked_receipt_explains_the_deliveries_waiting_for_it(self):
        self.lot_product.standard_price = 10
        receipt = self.picking(self.type_in, [(self.lot_product, 5)])
        receipt.move_ids.picked = True
        delivery = self.picking(self.type_out, [(self.lot_product, 3)])
        self.codes(receipt)
        self.codes(delivery)
        self.assertEqual(self.finding(delivery, 'not_enough_stock').verdict, 'incoming')
        self.rebuild()
        blocker = self.case_of('lot_missing', self.lot_product)
        symptom = self.case_of('not_enough_stock', self.lot_product)
        self.assertEqual(blocker.tier, 'stop')
        self.assertEqual(symptom.root_case_id, blocker, "The delivery waits for a receipt that cannot be validated.")
        self.assertTrue(blocker.is_root)
        self.assertIn('1 delivery', blocker.symptoms)
        self.assertIn('1 receipt', blocker.symptoms)
        self.assertIn('This causes 1 other problem:', blocker.summary)

    def test_value_of_one_product_is_counted_once(self):
        self.product.standard_price = 20
        self.picking(self.type_out, [(self.product, 3)])
        self.engine.scan_areas(self.company, areas=('product',))
        picking = self.env['stock.picking'].search([('product_id', '=', self.product.id),
                                                    ('state', 'not in', ('done', 'cancel'))], limit=1)
        self.codes(picking)
        self.rebuild()
        shortage = self.case_of('shortage', self.product)
        self.assertTrue(shortage.is_root)
        # Short 3 units and 3 units not reserved are the same 3 units: 60, not 120.
        self.assertAlmostEqual(shortage.total_value, 60.0)

    def test_urgency_orders_the_list(self):
        self.picking(self.type_in, [(self.lot_product, 5)]).move_ids.picked = True
        draft = self.picking(self.type_out, [(self.product, 1)], confirm=False)
        draft.scheduled_date = fields.Datetime.now() - timedelta(days=5)
        for picking in self.env['stock.picking'].search([('partner_id', '=', self.partner.id)]):
            self.codes(picking)
        self.rebuild()
        cases = self.Case.search([('state', '=', 'open'), ('root_case_id', '=', False),
                                  ('check_id.code', 'in', ('lot_missing', 'draft'))])
        self.assertEqual(cases.mapped('check_id.code'), ['lot_missing', 'draft'])
        self.assertEqual(cases.mapped('tier'), ['stop', 'tidy'])

    def test_problem_that_comes_back_is_counted(self):
        picking = self.picking(self.type_in, [(self.lot_product, 2)])
        picking.move_ids.picked = True
        self.codes(picking)
        self.rebuild()
        case = self.case_of('lot_missing', self.lot_product)
        picking.action_cancel()
        self.codes(picking)
        self.rebuild()
        self.assertEqual(case.state, 'solved')
        again = self.picking(self.type_in, [(self.lot_product, 2)])
        again.move_ids.picked = True
        self.codes(again)
        self.rebuild()
        self.assertEqual(case.state, 'open')
        self.assertEqual(case.recurrence_count, 1)
        self.assertTrue(case.last_solved_on)
        self.assertTrue(case.prevention)

    def test_products_with_the_same_aging_problem_are_one_line(self):
        check = self.env['prisma.doctor.check'].search([('code', '=', 'slow_moving')])
        for product in (self.product, self.lot_product):
            self.env['prisma.doctor.finding'].create({
                'check_id': check.id, 'severity': 'info', 'message': 'slow', 'product_id': product.id,
                'company_id': self.company.id})
        self.rebuild()
        cases = self.Case.search([('state', '=', 'open'), ('check_id', '=', check.id)])
        self.assertEqual(len(cases), 1)
        self.assertIn('2 products', cases.name)
        self.assertEqual(cases.finding_count, 2)

    # Cures ----------------------------------------------------------------
    def test_cure_a_whole_problem_in_one_click(self):
        self.type_out.reservation_method = 'manual'
        self.set_stock(self.product, self.stock, 10)
        pickings = self.picking(self.type_out, [(self.product, 2)]) | self.picking(self.type_out, [(self.product, 3)])
        for picking in pickings:
            self.codes(picking)
        self.rebuild()
        case = self.case_of('not_enough_stock', self.product)
        self.assertEqual(case.finding_count, 2)
        self.assertEqual(case.fix_id.code, 'check_availability')
        self.assertTrue(case.with_user(self.user).cure_allowed)
        case.with_user(self.user).action_cure()
        self.assertEqual(set(pickings.mapped('state')), {'assigned'})
        self.assertEqual(case.state, 'solved')
        logs = self.env['prisma.doctor.fix.log'].search([('case_id', '=', case.id)])
        self.assertEqual(len(logs), 2)
        self.assertEqual(set(logs.mapped('result')), {'done'})

    def test_user_cannot_use_a_manager_cure(self):
        check = self.env['prisma.doctor.check'].search([('code', '=', 'duplicate_quants')])
        self.env['prisma.doctor.finding'].create({
            'check_id': check.id, 'severity': 'warning', 'message': 'split', 'product_id': self.product.id,
            'company_id': self.company.id, 'fix_id': self.env.ref('prisma_inventory_doctor.fix_merge_quants').id})
        self.rebuild()
        case = self.case_of('duplicate_quants')
        self.assertFalse(case.with_user(self.user).cure_allowed)
        self.assertTrue(case.with_user(self.manager).cure_allowed)

    def test_clear_outdated_count(self):
        self.set_stock(self.product, self.stock, 5)
        quant = self.env['stock.quant']._gather(self.product, self.stock)
        quant.with_context(inventory_mode=True).inventory_quantity = 4
        # Goods moved after the count was entered.
        self.env.flush_all()
        self.env.cr.execute("UPDATE stock_quant SET quantity = 7 WHERE id = %s", (quant.id,))
        self.env.invalidate_all()
        self.assertTrue(quant.is_outdated)
        self.engine.scan_areas(self.company, areas=('location',))
        finding = self.env['prisma.doctor.finding'].search([('check_id.code', '=', 'count_outdated'),
                                                            ('state', '=', 'open'), ('quant_id', '=', quant.id)])
        self.assertEqual(finding.fix_id.code, 'clear_count')
        finding.with_user(self.user).action_apply_fix()
        self.assertFalse(quant.inventory_quantity_set)

    def test_operation_type_cures(self):
        ptype = self.env['stock.picking.type'].create({
            'name': 'Doctor moves', 'code': 'internal', 'sequence_code': 'DOC', 'warehouse_id': self.warehouse.id,
            'default_location_src_id': self.stock.id, 'default_location_dest_id': self.stock.id,
            'company_id': self.company.id})
        ptype.write({'use_create_lots': False, 'use_existing_lots': False})
        self.type_out.reservation_method = 'manual'
        self.engine.scan_areas(self.company, areas=('setup',))
        Finding = self.env['prisma.doctor.finding']
        no_lots = Finding.search([('check_id.code', '=', 'no_lots'), ('res_id', '=', ptype.id), ('state', '=', 'open')])
        manual = Finding.search([('check_id.code', '=', 'manual_reservation'), ('res_id', '=', self.type_out.id),
                                 ('state', '=', 'open')])
        self.assertEqual(no_lots.fix_id.code, 'allow_existing_lots')
        self.assertEqual(manual.fix_id.code, 'reserve_at_confirm')
        no_lots.with_user(self.manager).action_apply_fix()
        manual.with_user(self.manager).action_apply_fix()
        self.assertTrue(ptype.use_existing_lots)
        self.assertEqual(self.type_out.reservation_method, 'at_confirm')

    def test_raise_minimum(self):
        rule = self.env['stock.warehouse.orderpoint'].create({
            'product_id': self.product.id, 'location_id': self.stock.id, 'product_min_qty': 2, 'product_max_qty': 5})
        check = self.env['prisma.doctor.check'].search([('code', '=', 'min_too_low')])
        finding = self.env['prisma.doctor.finding'].create({
            'check_id': check.id, 'severity': 'warning', 'message': 'low', 'product_id': self.product.id,
            'company_id': self.company.id, 'res_model': 'stock.warehouse.orderpoint', 'res_id': rule.id,
            'cure_value': 8, 'fix_id': self.env.ref('prisma_inventory_doctor.fix_raise_minimum').id})
        finding.with_user(self.manager).action_apply_fix()
        self.assertEqual(rule.product_min_qty, 8)
        self.assertEqual(rule.product_max_qty, 8)
        self.assertEqual(finding.state, 'solved')

    def test_make_to_order_line_takes_the_stock_on_hand(self):
        self.set_stock(self.product, self.stock, 5)
        receipt = self.picking(self.type_in, [(self.product, 4)])
        delivery = self.picking(self.type_out, [(self.product, 4)], confirm=False)
        delivery.move_ids.write({'procure_method': 'make_to_order', 'move_orig_ids': [(6, 0, receipt.move_ids.ids)]})
        delivery.action_confirm()
        self.assertIn('mto_waiting', self.codes(delivery))
        finding = self.finding(delivery, 'mto_waiting')
        self.assertEqual(finding.fix_id.code, 'use_stock')
        finding.with_user(self.manager).action_apply_fix()
        self.assertEqual(delivery.state, 'assigned')
        self.assertEqual(receipt.state, 'assigned', "The receipt stays open and refills the stock.")

    def test_order_now_creates_a_request_for_quotation(self):
        if 'purchase.order.line' not in self.env or not self.env.ref('purchase_stock.route_warehouse0_buy',
                                                                      raise_if_not_found=False):
            self.skipTest("needs Purchase")
        vendor = self.env['res.partner'].create({'name': 'Doctor vendor'})
        self.product.write({'seller_ids': [(0, 0, {'partner_id': vendor.id, 'price': 5})]})
        self.warehouse.buy_to_resupply = True
        self.picking(self.type_out, [(self.product, 6)])
        self.engine.scan_areas(self.company, areas=('product',))
        self.rebuild()
        case = self.case_of('shortage', self.product)
        self.assertEqual(case.fix_id.code, 'order_now')
        case.with_user(self.manager).action_cure()
        line = self.env['purchase.order.line'].search([('product_id', '=', self.product.id)])
        self.assertTrue(line)
        self.assertEqual(line.order_id.partner_id, vendor)
        self.assertGreaterEqual(line.product_qty, 6)

    def test_failed_cure_is_recorded_and_explained(self):
        check = self.env['prisma.doctor.check'].search([('code', '=', 'min_too_low')])
        finding = self.env['prisma.doctor.finding'].create({
            'check_id': check.id, 'severity': 'warning', 'message': 'low', 'product_id': self.product.id,
            'company_id': self.company.id, 'fix_id': self.env.ref('prisma_inventory_doctor.fix_raise_minimum').id})
        self.rebuild()
        result = finding.case_id.with_user(self.manager).action_cure()
        self.assertEqual(result['params']['type'], 'warning')
        log = self.env['prisma.doctor.fix.log'].search([('check_id', '=', check.id)])
        self.assertEqual(log.result, 'failed')
        self.assertTrue(log.note)

    # New checks -----------------------------------------------------------
    def test_ready_but_not_validated(self):
        self.set_stock(self.product, self.stock, 5)
        picking = self.picking(self.type_out, [(self.product, 2)])
        picking.scheduled_date = fields.Datetime.now() - timedelta(days=4)
        self.assertEqual(picking.state, 'assigned')
        self.assertIn('ready_late', self.codes(picking))
        self.assertIn('4 days late', self.finding(picking, 'ready_late').message)

    def test_planned_after_the_deadline(self):
        picking = self.picking(self.type_out, [(self.product, 2)])
        picking.write({'date_deadline': fields.Datetime.now() - timedelta(days=1)})
        picking.scheduled_date = fields.Datetime.now() + timedelta(days=3)
        self.assertIn('deadline_issue', self.codes(picking))

    def test_stock_stuck_in_transit(self):
        transit = self.env['stock.location'].create({'name': 'Doctor transit', 'usage': 'transit',
                                                     'company_id': self.company.id})
        self.set_stock(self.product, transit, 3)
        quant = self.env['stock.quant']._gather(self.product, transit)
        quant.in_date = fields.Datetime.now() - timedelta(days=30)
        self.engine.scan_stock(self.company)
        finding = self.env['prisma.doctor.finding'].search([('check_id.code', '=', 'transit_stuck'),
                                                            ('location_id', '=', transit.id), ('state', '=', 'open')])
        self.assertTrue(finding)
        self.assertEqual(finding.fix_id.code, 'request_count')

    def test_partner_location_typed_as_stock(self):
        vendors = self.env.ref('stock.stock_location_suppliers')
        self.env.flush_all()
        self.env.cr.execute("UPDATE stock_location SET usage = 'internal' WHERE id = %s", (vendors.id,))
        self.env.invalidate_all()
        self.engine.scan_areas(self.company, areas=('setup',))
        finding = self.env['prisma.doctor.finding'].search([('check_id.code', '=', 'location_usage'),
                                                            ('res_id', '=', vendors.id), ('state', '=', 'open')])
        self.assertTrue(finding)

    def test_excess_stock_never_contradicts_a_shortage(self):
        self.set_stock(self.product, self.stock, 20)
        self.env['stock.warehouse.orderpoint'].create({
            'product_id': self.product.id, 'location_id': self.stock.id, 'product_min_qty': 2,
            'product_max_qty': 5})
        self.picking(self.type_out, [(self.product, 30)])
        self.engine.scan_areas(self.company, areas=('product',))
        excess = self.env['prisma.doctor.finding'].search([('check_id.code', '=', 'excess_stock'),
                                                           ('product_id', '=', self.product.id),
                                                           ('state', '=', 'open')])
        self.assertFalse(excess, "20 on hand is not excess when 30 are already promised.")

    # Screens --------------------------------------------------------------
    def test_menu_has_three_entries(self):
        root = self.env.ref('prisma_inventory_doctor.menu_doctor_root')
        self.assertEqual(root.child_id.mapped('name'), ['Problems', 'Examine', 'Settings'])

    def test_examine_each_subject(self):
        self.set_stock(self.product, self.stock, 5)
        picking = self.picking(self.type_out, [(self.product, 2)])
        Examine = self.env['prisma.doctor.examine'].with_user(self.user)
        exam = Examine.create({'subject': 'product', 'product_id': self.product.id})
        action = exam.action_examine()
        self.assertEqual(action['res_model'], 'prisma.doctor.examine')
        self.assertTrue(exam.examined)
        self.assertIn('Where the stock is', exam.report_html)
        self.assertIn(picking.name, exam.report_html)
        action = Examine.create({'subject': 'transfer', 'picking_id': picking.id}).action_examine()
        self.assertEqual(action['res_id'], picking.id)
        action = Examine.create({'subject': 'route', 'product_id': self.product.id,
                                 'warehouse_id': self.warehouse.id}).action_examine()
        self.assertEqual(action['res_model'], 'prisma.doctor.route.explainer')
        action = Examine.create({'subject': 'location', 'location_id': self.stock.id}).action_examine()
        self.assertEqual(action['res_model'], 'prisma.doctor.stock.truth')
        action = Examine.create({'subject': 'inventory'}).action_examine()
        self.assertEqual(action['tag'], 'prisma_doctor_dashboard')

    def test_vital_signs_are_read_not_recomputed(self):
        self.engine.scan_everything(self.company)
        Vitals = self.env['prisma.doctor.vitals']
        rows = Vitals.search([('company_id', '=', self.company.id)])
        self.assertEqual(len(rows), 1)
        computed = rows.computed_on
        data = self.env['prisma.doctor.dashboard'].with_user(self.user).get_data()
        self.assertEqual(len(Vitals.search([('company_id', '=', self.company.id)])), 1)
        self.assertEqual(rows.computed_on, computed, "Opening the page does not compute anything.")
        keys = [row['key'] for section in data['sections'] for row in section['rows']]
        self.assertIn('accuracy', keys)
        self.assertIn('fill_rate', keys)

    def test_valuation_is_read_once_a_day(self):
        self.engine.scan_areas(self.company, areas=('valuation',), force=True)
        self.assertFalse(self.engine._valuation_due())
        self.env['ir.config_parameter'].sudo().set_str(
            'prisma_inventory_doctor.last_valuation_scan',
            fields.Datetime.to_string(fields.Datetime.now() - timedelta(days=2)))
        self.assertTrue(self.engine._valuation_due())
