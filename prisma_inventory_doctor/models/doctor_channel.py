from odoo import _, api, fields, models
from odoo.exceptions import ValidationError
from odoo.fields import Domain
from odoo.tools.safe_eval import safe_eval


class PrismaDoctorChannel(models.Model):
    """A place where stock is published: a webshop, a marketplace, a sales team.

    The channel says which locations feed it and how the quantity to publish
    is worked out. If another app stores the quantity it last sent, the channel
    can read that field too, so the stock truth report can compare both.
    """
    _name = 'prisma.doctor.channel'
    _description = 'Inventory Doctor sales channel'
    _order = 'sequence, name'

    name = fields.Char(required=True)
    active = fields.Boolean(default=True)
    sequence = fields.Integer(default=10)
    company_id = fields.Many2one('res.company', required=True, default=lambda self: self.env.company)
    location_ids = fields.Many2many('stock.location', string='Stock taken from', required=True,
                                    domain="[('usage', '=', 'internal'), ('company_id', 'in', [company_id, False])]",
                                    help="Sub locations are included.")
    formula = fields.Selection([
        ('available', 'Free to use (on hand minus reserved)'),
        ('on_hand', 'On hand'),
        ('forecast', 'Forecast (on hand plus incoming minus outgoing)'),
    ], required=True, default='available')
    buffer_type = fields.Selection([('none', 'No buffer'), ('fixed', 'Fixed quantity'), ('percent', 'Percentage')],
                                   default='none', required=True, string='Safety buffer')
    buffer_value = fields.Float(help="Kept back from what is published.")
    published_model_id = fields.Many2one(
        'ir.model', string='Published quantity is stored in', ondelete='cascade',
        domain="[('transient', '=', False)]",
        help="Optional. The model of another app that keeps the quantity it last sent to the channel.")
    published_model = fields.Char(related='published_model_id.model')
    published_product_field_id = fields.Many2one(
        'ir.model.fields', string='Product field', ondelete='cascade',
        domain="[('model_id', '=', published_model_id), ('ttype', '=', 'many2one'), "
               "('relation', 'in', ('product.product', 'product.template'))]")
    published_qty_field_id = fields.Many2one(
        'ir.model.fields', string='Quantity field', ondelete='cascade',
        domain="[('model_id', '=', published_model_id), ('ttype', 'in', ('integer', 'float'))]")
    published_domain = fields.Char(string='Only records matching', default='[]',
                                   help="Optional filter on the published records, for example one store only.")
    note = fields.Text()

    @api.constrains('published_model_id', 'published_product_field_id', 'published_qty_field_id')
    def _check_published_fields(self):
        for channel in self:
            if channel.published_model_id and not (channel.published_product_field_id and channel.published_qty_field_id):
                raise ValidationError(_("Choose both the product field and the quantity field, or leave the "
                                        "published model empty."))

    @api.onchange('published_model_id')
    def _onchange_published_model(self):
        self.published_product_field_id = False
        self.published_qty_field_id = False

    def _apply_buffer(self, qty):
        self.ensure_one()
        if self.buffer_type == 'fixed':
            qty -= self.buffer_value
        elif self.buffer_type == 'percent':
            qty -= qty * self.buffer_value / 100.0
        return max(qty, 0.0)

    def _expected_quantities(self, products):
        """Quantity this channel should publish, per product id."""
        self.ensure_one()
        out = {}
        for location in self.location_ids:
            ctx_products = products.with_context(location=location.id)
            for product in ctx_products:
                if self.formula == 'available':
                    qty = product.free_qty
                elif self.formula == 'on_hand':
                    qty = product.qty_available
                else:
                    qty = product.virtual_available
                out[product.id] = out.get(product.id, 0.0) + qty
        return {pid: self._apply_buffer(qty) for pid, qty in out.items()}

    def _published_quantities(self, products):
        """Quantity the other app says it published, per product id, or None."""
        self.ensure_one()
        if not self.published_model or self.published_model not in self.env:
            return None
        Model = self.env[self.published_model].sudo()
        product_field = self.published_product_field_id.name
        qty_field = self.published_qty_field_id.name
        relation = self.published_product_field_id.relation
        try:
            domain = Domain(safe_eval(self.published_domain or '[]'))
        except Exception:
            domain = Domain.TRUE
        if relation == 'product.product':
            domain &= Domain(product_field, 'in', products.ids)
        else:
            domain &= Domain(product_field, 'in', products.product_tmpl_id.ids)
        out = {}
        for record in Model.search(domain):
            target = record[product_field]
            ids = [target.id] if relation == 'product.product' else target.product_variant_ids.ids
            for pid in ids:
                out[pid] = out.get(pid, 0.0) + (record[qty_field] or 0.0)
        return out

    @api.model
    def _create_presets(self):
        """Create channels for connectors that store the quantity they last sent."""
        presets = [
            ('prisma_amazon_connector', 'Amazon'),
            ('prisma_bol_connector', 'bol.com'),
        ]
        Module = self.env['ir.module.module'].sudo()
        for module, label in presets:
            if not Module.search_count([('name', '=', module), ('state', '=', 'installed')]):
                continue
            fields_found = self.env['ir.model.fields'].sudo().search([
                ('name', '=', 'last_stock_sent'), ('model_id.model', 'like', module.split('_')[1])])
            for qty_field in fields_found:
                product_field = self.env['ir.model.fields'].sudo().search([
                    ('model_id', '=', qty_field.model_id.id), ('ttype', '=', 'many2one'),
                    ('relation', 'in', ('product.product', 'product.template'))], limit=1)
                if not product_field or self.search_count([('published_model_id', '=', qty_field.model_id.id)]):
                    continue
                warehouse = self.env['stock.warehouse'].search([('company_id', '=', self.env.company.id)], limit=1)
                self.create({
                    'name': label,
                    'location_ids': [(6, 0, warehouse.lot_stock_id.ids)],
                    'published_model_id': qty_field.model_id.id,
                    'published_product_field_id': product_field.id,
                    'published_qty_field_id': qty_field.id,
                    'note': _("Created automatically because the %s connector is installed. Check the locations.", label),
                })
        return True
