from odoo.tests import Form, tagged

from .common import DoctorCase


@tagged('post_install', '-at_install')
class TestTools(DoctorCase):

    def test_route_explainer_one_step(self):
        self.warehouse.delivery_steps = 'ship_only'
        wizard = self.env['prisma.doctor.route.explainer'].create({
            'product_id': self.product.id, 'warehouse_id': self.warehouse.id, 'need': 'deliver'})
        wizard.action_explain()
        self.assertEqual(len(wizard.step_ids), 1)
        self.assertEqual(wizard.step_ids.location_src_id, self.stock)
        self.assertIn('warehouse', wizard.step_ids.route_reason)

    def test_route_explainer_two_steps(self):
        self.warehouse.delivery_steps = 'pick_ship'
        wizard = self.env['prisma.doctor.route.explainer'].create({
            'product_id': self.product.id, 'warehouse_id': self.warehouse.id, 'need': 'deliver'})
        wizard.action_explain()
        self.assertEqual(len(wizard.step_ids), 2)
        pick, ship = wizard.step_ids
        self.assertEqual(pick.location_src_id, self.stock)
        self.assertEqual(pick.location_dest_id, self.warehouse.wh_output_stock_loc_id)
        self.assertEqual(ship.action_label, 'Push')
        self.assertEqual(ship.location_dest_id, self.customer)

    def test_route_explainer_no_rule(self):
        lonely = self.env['stock.location'].create({'name': 'Doctor lonely', 'location_id': self.stock.location_id.id})
        wizard = self.env['prisma.doctor.route.explainer'].create({
            'product_id': self.product.id, 'warehouse_id': self.warehouse.id, 'need': 'location',
            'location_id': lonely.id})
        wizard.action_explain()
        self.assertFalse(wizard.step_ids)
        self.assertIn('No rule', wizard.summary)

    def test_stock_truth_and_channel(self):
        self.set_stock(self.product, self.stock, 10)
        self.picking(self.type_out, [(self.product, 4)])
        orderpoint = self.env['stock.warehouse.orderpoint'].create({
            'product_id': self.product.id, 'location_id': self.stock.id, 'product_min_qty': 2, 'product_max_qty': 8})
        model = self.env['ir.model']._get('stock.warehouse.orderpoint')
        channel = self.env['prisma.doctor.channel'].create({
            'name': 'Doctor shop', 'location_ids': [(6, 0, self.stock.ids)], 'formula': 'available',
            'buffer_type': 'fixed', 'buffer_value': 1,
            'published_model_id': model.id,
            'published_product_field_id': self.env['ir.model.fields']._get('stock.warehouse.orderpoint', 'product_id').id,
            'published_qty_field_id': self.env['ir.model.fields']._get('stock.warehouse.orderpoint', 'product_min_qty').id,
            'published_domain': "[('id', '=', %d)]" % orderpoint.id,
        })
        report = self.env['prisma.doctor.stock.truth'].create({
            'location_id': self.stock.id, 'product_ids': [(6, 0, self.product.ids)],
            'channel_ids': [(6, 0, channel.ids)], 'only_problems': False})
        report.action_run()
        line = report.line_ids
        self.assertEqual(line.on_hand, 10)
        self.assertEqual(line.reserved, 4)
        self.assertEqual(line.free, 6)
        channel_line = report.channel_line_ids
        self.assertEqual(channel_line.expected, 5, "6 free minus a buffer of 1")
        self.assertEqual(channel_line.published, 2)
        self.assertEqual(channel_line.difference, -3)
        self.assertTrue(channel_line.problem)

    def test_settings_save(self):
        settings = Form(self.env['res.config.settings'])
        settings.doctor_scan_interval = 3
        settings.doctor_scan_interval_type = 'days'
        settings.doctor_ignored_type_ids.add(self.type_int)
        settings.save().execute()
        cron = self.env.ref('prisma_inventory_doctor.ir_cron_doctor_scan')
        self.assertEqual((cron.interval_number, cron.interval_type), (3, 'days'))
        self.assertIn(self.type_int.id, self.engine._ignored_picking_types())

    def test_dashboard_counts(self):
        picking = self.picking(self.type_out, [], confirm=False)
        self.codes(picking)
        check = self.env.ref('prisma_inventory_doctor.check_empty_transfer')
        self.assertGreaterEqual(check.open_count, 1)
        action = check.action_open_findings()
        self.assertIn(('check_id', '=', check.id), action['domain'])

    def test_print_diagnosis(self):
        picking = self.picking(self.type_out, [], confirm=False)
        self.codes(picking)
        html = self.env['ir.actions.report']._render_qweb_html(
            'prisma_inventory_doctor.report_doctor', picking.ids)[0]
        self.assertIn(b'Transfer has no products', html)

    def test_route_explainer_buy_names_the_vendor(self):
        buy = self.env.ref('purchase_stock.route_warehouse0_buy', raise_if_not_found=False)
        if not buy:
            self.skipTest('Purchase is not installed')
        vendor = self.env['res.partner'].create({'name': 'Doctor Vendor'})
        self.product.write({'seller_ids': [(0, 0, {'partner_id': vendor.id, 'price': 4.0})]})
        self.warehouse.write({'reception_steps': 'one_step', 'buy_to_resupply': True})
        if buy.product_selectable:
            self.product.route_ids = [(6, 0, buy.ids)]
        wizard = self.env['prisma.doctor.route.explainer'].create({
            'product_id': self.product.id, 'warehouse_id': self.warehouse.id, 'need': 'replenish'})
        wizard.action_explain()
        buy_step = wizard.step_ids.filtered(lambda s: 'request for quotation' in (s.explanation or ''))
        self.assertTrue(buy_step, wizard.step_ids.mapped('explanation'))
        self.assertIn('Doctor Vendor', buy_step.explanation)
        self.product.seller_ids.unlink()
        wizard.action_explain()
        self.assertTrue(wizard.summary)
        self.assertEqual(wizard._vendor(self.product), self.env['res.partner'])
