from odoo.tests import TransactionCase


class DoctorCase(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env = cls.env(context=dict(cls.env.context, tracking_disable=True))
        cls.engine = cls.env['prisma.doctor.engine']
        cls.company = cls.env.company
        cls.warehouse = cls.env['stock.warehouse'].search([('company_id', '=', cls.company.id)], limit=1)
        cls.stock = cls.warehouse.lot_stock_id
        cls.shelf = cls.env['stock.location'].create({'name': 'Doctor shelf', 'location_id': cls.stock.id})
        cls.supplier = cls.env.ref('stock.stock_location_suppliers')
        cls.customer = cls.env.ref('stock.stock_location_customers')
        cls.type_in = cls.warehouse.in_type_id
        cls.type_out = cls.warehouse.out_type_id
        cls.type_int = cls.warehouse.int_type_id
        cls.partner = cls.env['res.partner'].create({'name': 'Doctor customer'})
        cls.product = cls.env['product.product'].create({'name': 'Doctor chair', 'is_storable': True})
        cls.lot_product = cls.env['product.product'].create(
            {'name': 'Doctor lamp', 'is_storable': True, 'tracking': 'lot'})
        cls.serial_product = cls.env['product.product'].create(
            {'name': 'Doctor phone', 'is_storable': True, 'tracking': 'serial'})
        # Odoo's own default for operation types may change; the tests set what they need.
        cls.type_out.write({'reservation_method': 'at_confirm', 'create_backorder': 'ask'})

    def set_stock(self, product, location, qty, lot=None):
        self.env['stock.quant']._update_available_quantity(product, location, qty, lot_id=lot)

    def picking(self, ptype, lines, src=None, dest=None, confirm=True):
        src = src or ptype.default_location_src_id
        dest = dest or ptype.default_location_dest_id
        picking = self.env['stock.picking'].create({
            'picking_type_id': ptype.id,
            'location_id': src.id,
            'location_dest_id': dest.id,
            'partner_id': self.partner.id,
            'move_ids': [(0, 0, {
                'product_id': product.id,
                'product_uom_qty': qty,
                'location_id': src.id,
                'location_dest_id': dest.id,
            }) for product, qty in lines],
        })
        if confirm:
            picking.action_confirm()
        return picking

    def codes(self, picking, rehearse=False):
        self.engine.diagnose_pickings(picking, rehearse=rehearse)
        return set(picking.doctor_finding_ids.mapped('check_id.code'))

    def finding(self, picking, code):
        return picking.doctor_finding_ids.filtered(lambda f: f.check_id.code == code)
