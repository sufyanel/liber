from odoo import fields
from odoo.tests import tagged

from .common import DoctorCase


@tagged('post_install', '-at_install')
class TestRevamp(DoctorCase):
    """Diagnoses, quantities, valuation, overview and the route explainer."""

    def stock_codes(self, code, **domain):
        self.engine.scan_stock(self.company)
        search = [('scope', '=', 'stock'), ('state', '=', 'open'), ('check_id.code', '=', code)]
        search += [(k, '=', v) for k, v in domain.items()]
        return self.env['prisma.doctor.finding'].search(search)

    # Diagnoses ------------------------------------------------------------
    def test_repeats_become_one_diagnosis_with_root_cause(self):
        pickings = self.env['stock.picking']
        for _i in range(3):
            pickings |= self.picking(self.type_out, [(self.product, 2)])
        self.engine.diagnose_pickings(pickings)
        self.engine.scan_areas(self.company, areas=('product',))
        Case = self.env['prisma.doctor.case']
        Case._rebuild(self.company)
        not_reserved = Case.search([('check_id.code', '=', 'not_enough_stock'), ('product_id', '=', self.product.id),
                                    ('state', '=', 'open')])
        self.assertEqual(len(not_reserved), 1, "Three transfers, one diagnosis.")
        self.assertEqual(not_reserved.finding_count, 3)
        self.assertEqual(not_reserved.picking_count, 3)
        self.assertIn('On 3 transfers', not_reserved.summary)
        shortage = Case.search([('check_id.code', '=', 'shortage'), ('product_id', '=', self.product.id)])
        self.assertTrue(shortage.is_root)
        self.assertEqual(not_reserved.root_case_id, shortage)
        self.assertEqual(shortage.child_count, 1)
        self.assertEqual(not_reserved.action_open_pickings()['domain'][0][2], pickings.ids)

    def test_diagnosis_solved_when_findings_go(self):
        picking = self.picking(self.type_out, [(self.product, 2)])
        self.engine.diagnose_pickings(picking)
        Case = self.env['prisma.doctor.case']
        Case._rebuild(self.company)
        case = Case.search([('check_id.code', '=', 'not_enough_stock'), ('product_id', '=', self.product.id)])
        self.assertEqual(case.state, 'open')
        self.set_stock(self.product, self.stock, 5)
        picking.action_assign()
        self.engine.diagnose_pickings(picking)
        Case._rebuild(self.company)
        self.assertEqual(case.state, 'solved')

    # Quantities -------------------------------------------------------------
    def test_stock_that_does_not_match_moves(self):
        self.set_stock(self.product, self.stock, 5)  # inventory mode creates no move here
        finding = self.stock_codes('quant_vs_moves', product_id=self.product.id)
        self.assertTrue(finding, "Stock written without a move is reported.")
        self.assertIn('done moves add up to 0', finding.message)
        # Stock received with a real transfer agrees with its moves.
        other = self.env['product.product'].create({'name': 'Doctor lamp', 'is_storable': True})
        receipt = self.picking(self.type_in, [(other, 4)])
        receipt.move_ids.quantity = 4
        receipt.move_ids.picked = True
        receipt.button_validate()
        self.assertFalse(self.stock_codes('quant_vs_moves', product_id=other.id))

    def test_duplicate_and_dust(self):
        self.set_stock(self.product, self.stock, 5)
        quant = self.env['stock.quant']._gather(self.product, self.stock)
        self.env.flush_all()
        self.env.cr.execute("""INSERT INTO stock_quant (product_id, location_id, company_id, quantity, reserved_quantity,
                                                        in_date, create_date, write_date, create_uid, write_uid)
                               SELECT product_id, location_id, company_id, 2, 0, now(), now(), now(), 1, 1
                                 FROM stock_quant WHERE id = %s""", (quant.id,))
        self.env.invalidate_all()
        finding = self.stock_codes('duplicate_quants', product_id=self.product.id)
        self.assertIn('split over 2 stock records', finding.message)
        self.assertEqual(finding.fix_id.code, 'repair_reservation')
        dust = self.env['product.product'].create({'name': 'Doctor dust', 'is_storable': True})
        self.set_stock(dust, self.shelf, 1)
        self.env.flush_all()
        self.env.cr.execute("UPDATE stock_quant SET quantity = 0.0000001 WHERE product_id = %s", (dust.id,))
        self.env.invalidate_all()
        self.assertTrue(self.stock_codes('quant_residue', product_id=dust.id))

    def test_archived_location_with_stock(self):
        self.set_stock(self.product, self.shelf, 3)
        # Odoo refuses to archive a location with stock; imports and older versions did not.
        self.env.flush_all()
        self.env.cr.execute("UPDATE stock_location SET active = false WHERE id = %s", (self.shelf.id,))
        self.env.invalidate_all()
        finding = self.stock_codes('archived_location', location_id=self.shelf.id)
        self.assertTrue(finding)
        self.assertIn('balance sheet', finding.impact)

    # Valuation --------------------------------------------------------------
    def test_valuation_checks_run(self):
        if 'total_value' not in self.env['product.product']._fields:
            self.skipTest("stock_account is not installed")
        self.engine.scan_areas(self.company, areas=('valuation',))
        found = self.env['prisma.doctor.finding'].search([('scope', '=', 'valuation'), ('state', '=', 'open')])
        for finding in found:
            self.assertTrue(finding.cause and finding.action_text)

    # Overview ---------------------------------------------------------------
    def test_overview_data(self):
        self.picking(self.type_out, [(self.product, 2)])
        self.engine.scan_everything(self.company)
        data = self.env['prisma.doctor.dashboard'].get_data()
        areas = [s['area'] for s in data['sections']]
        self.assertEqual(areas, ['accuracy', 'availability', 'replenishment', 'aging', 'valuation'])
        for section in data['sections']:
            for row in section['rows']:
                self.assertTrue(row['label'] and row['value'] is not None)
        self.assertTrue(data['views']['case_list'] and data['views']['health_graph'])
        self.assertEqual([t['tier'] for t in data['tiers']], ['stop', 'risk', 'numbers', 'money', 'tidy'])
        self.assertGreaterEqual(sum(t['count'] for t in data['tiers']), 1)
        self.assertTrue(data['computed_on'])

    # Route explainer ---------------------------------------------------------
    def test_explainer_says_what_happens_when_short(self):
        self.set_stock(self.product, self.stock, 1)
        wizard = self.env['prisma.doctor.route.explainer'].create({
            'product_id': self.product.id, 'warehouse_id': self.warehouse.id, 'need': 'deliver', 'quantity': 3})
        wizard.action_explain()
        self.assertIn('Only 1', wizard.report_html)
        self.assertIn('Nothing refills it automatically', wizard.report_html)
        self.env['stock.warehouse.orderpoint'].create({
            'product_id': self.product.id, 'location_id': self.stock.id, 'product_min_qty': 2,
            'product_max_qty': 5, 'trigger': 'manual'})
        wizard.action_explain()
        self.assertIn('Reordering rule', wizard.report_html)
        self.assertIn('Manual', wizard.report_html)
        self.assertIn('Odoo looks for a rule', wizard.routes_html)

    def test_explainer_explains_a_transfer(self):
        self.warehouse.delivery_steps = 'pick_ship'
        self.set_stock(self.product, self.stock, 5)
        group = self.env['stock.reference'].create({'name': 'Doctor order'}) \
            if 'stock.reference' in self.env else False
        values = {'warehouse_id': self.warehouse}
        if group and 'reference_ids' in self.env['stock.move']._fields:
            values['reference_ids'] = group
        self.env['stock.rule'].run([self.env['stock.rule'].Procurement(
            self.product, 2, self.product.uom_id, self.env.ref('stock.stock_location_customers'), 'Doctor',
            'Doctor', self.company, values)])
        # Odoo 20 creates the shipping step once the pick is done (push rule), so explain the pick.
        ship = self.env['stock.picking'].search([('picking_type_id', '=', self.warehouse.pick_type_id.id),
                                                 ('product_id', '=', self.product.id)], limit=1, order='id desc')
        self.assertTrue(ship)
        wizard = self.env['prisma.doctor.route.explainer'].with_context(
            active_model='stock.picking', active_id=ship.id).create({})
        self.assertEqual(wizard.need, 'transfer')
        wizard.action_explain()
        self.assertIn(ship.name, wizard.report_html)
        self.assertIn('by rule', wizard.report_html)
