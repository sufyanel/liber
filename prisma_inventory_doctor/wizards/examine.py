"""Examine: one place to look closely at the whole inventory, a product, a transfer, a route or a location."""
from markupsafe import Markup, escape

from odoo import _, api, fields, models
from odoo.exceptions import UserError

from ..models.doctor_engine import qty_text


class PrismaDoctorExamine(models.TransientModel):
    _name = 'prisma.doctor.examine'
    _description = 'Inventory Doctor examination'

    subject = fields.Selection([
        ('inventory', 'The whole inventory'),
        ('product', 'A product'),
        ('transfer', 'A transfer'),
        ('route', 'How a product is supplied'),
        ('location', 'A location'),
    ], required=True, default='product', string='Examine')
    company_id = fields.Many2one('res.company', required=True, default=lambda self: self.env.company)
    product_id = fields.Many2one('product.product', domain=[('is_storable', '=', True)])
    picking_id = fields.Many2one('stock.picking', string='Transfer', domain="[('company_id', '=', company_id)]")
    location_id = fields.Many2one('stock.location', string='Location',
                                  domain="[('usage', 'in', ('internal', 'view', 'transit')), "
                                         "('company_id', 'in', [company_id, False])]")
    warehouse_id = fields.Many2one('stock.warehouse', domain="[('company_id', '=', company_id)]",
                                   default=lambda self: self.env['stock.warehouse'].search(
                                       [('company_id', '=', self.env.company.id)], limit=1))
    quantity = fields.Float(default=1.0, digits='Product Unit')
    examined = fields.Boolean(readonly=True)
    report_html = fields.Html(readonly=True, sanitize=False)
    case_ids = fields.Many2many('prisma.doctor.case', string='Problems', readonly=True)
    status = fields.Selection([
        ('blocker', 'Blocks work'),
        ('warning', 'Needs attention'),
        ('info', 'Good to know'),
        ('ok', 'Healthy'),
    ], readonly=True)
    summary = fields.Text(readonly=True)

    @api.depends('subject', 'product_id', 'examined')
    def _compute_display_name(self):
        for exam in self:
            exam.display_name = _("Examine: %s", exam.product_id.display_name) if exam.examined and exam.product_id \
                else _("Examine")

    @api.model
    def default_get(self, fields_list):
        res = super().default_get(fields_list)
        ctx = self.env.context
        if ctx.get('active_model') == 'product.template' and ctx.get('active_id'):
            res.update(subject='product',
                       product_id=self.env['product.template'].browse(ctx['active_id']).product_variant_ids[:1].id)
        elif ctx.get('active_model') == 'product.product' and ctx.get('active_id'):
            res.update(subject='product', product_id=ctx['active_id'])
        return res

    # ------------------------------------------------------------------
    # Entry points
    # ------------------------------------------------------------------
    @api.model
    def open_product(self, product, company=None):
        if not product:
            raise UserError(_("Choose a product."))
        wizard = self.create({'subject': 'product', 'product_id': product.id,
                              'company_id': (company or self.env.company).id})
        return wizard.action_examine()

    def action_examine(self):
        self.ensure_one()
        method = getattr(self, '_examine_%s' % self.subject)
        return method()

    def action_again(self):
        self.ensure_one()
        self.write({'examined': False, 'report_html': False, 'case_ids': [(5, 0, 0)], 'status': False,
                    'summary': False})
        return self._reopen()

    def _reopen(self):
        return {'type': 'ir.actions.act_window', 'res_model': self._name, 'res_id': self.id, 'view_mode': 'form',
                'views': [(False, 'form')], 'target': 'current', 'name': _('Examine')}

    def _examine_inventory(self):
        return {'type': 'ir.actions.client', 'tag': 'prisma_doctor_dashboard', 'name': _('Inventory vital signs')}

    def _examine_transfer(self):
        if not self.picking_id:
            raise UserError(_("Choose the transfer to examine."))
        return self.picking_id.action_doctor_diagnose()

    def _examine_route(self):
        if not self.product_id or not self.warehouse_id:
            raise UserError(_("Choose a product and a warehouse."))
        explainer = self.env['prisma.doctor.route.explainer'].create({
            'need': 'deliver', 'product_id': self.product_id.id, 'warehouse_id': self.warehouse_id.id,
            'company_id': self.company_id.id, 'quantity': self.quantity or 1.0})
        return explainer.action_explain()

    def _examine_location(self):
        if not self.location_id:
            raise UserError(_("Choose the location to examine."))
        report = self.env['prisma.doctor.stock.truth'].create({
            'location_id': self.location_id.id, 'company_id': self.company_id.id, 'only_problems': False})
        return report.action_run()

    # ------------------------------------------------------------------
    # Product examination
    # ------------------------------------------------------------------
    def _examine_product(self):
        if not self.product_id:
            raise UserError(_("Choose the product to examine."))
        company = self.company_id
        product = self.product_id.with_company(company).with_context(allowed_company_ids=[company.id])
        Health = self.env['prisma.doctor.product.health'].sudo()
        health = Health.search([('product_id', '=', product.id), ('company_id', '=', company.id)], limit=1)
        if not health:
            # Not scanned yet: check this product now; the movement figures come with the next full scan.
            Health._checkup(company, products=product)
            health = Health.search([('product_id', '=', product.id), ('company_id', '=', company.id)], limit=1)
        cases = self.env['prisma.doctor.case'].search([
            ('company_id', '=', company.id), ('state', '=', 'open'), '|', ('product_id', '=', product.id),
            ('finding_ids.product_id', '=', product.id)])
        self.write({
            'examined': True,
            'status': health.status or 'ok',
            'summary': health.summary or False,
            'case_ids': [(6, 0, cases.ids)],
            'report_html': self._product_html(product, health, company),
        })
        return self._reopen()

    def _product_html(self, product, health, company):
        uom = product.uom_id
        currency = company.currency_id
        q = lambda value: '%s %s' % (qty_text(value), uom.name)  # noqa: E731

        def table(headers, rows, empty):
            if not rows:
                return Markup('<p class="text-muted">%s</p>') % empty
            head = Markup('').join(Markup('<th>%s</th>') % h for h in headers)
            body = Markup('').join(
                Markup('<tr>%s</tr>') % Markup('').join(Markup('<td>%s</td>') % c for c in row) for row in rows)
            return Markup('<table class="table table-sm o_doctor_table"><thead><tr>%s</tr></thead>'
                          '<tbody>%s</tbody></table>') % (head, body)

        figures = [
            (_("On hand"), q(product.qty_available)), (_("Free to use"), q(product.free_qty)),
            (_("Coming in"), q(product.incoming_qty)), (_("Going out"), q(product.outgoing_qty)),
            (_("Forecast"), q(product.virtual_available)),
            (_("Stock value"), currency.format(health.value or 0.0)),
        ]
        if health:
            movement = dict(health._fields['stock_class']._description_selection(self.env)).get(health.stock_class)
            figures += [(_("Movement"), movement or '-'),
                        (_("Used in the period"), q(health.out_qty)),
                        (_("Days of supply"), _("no use") if health.days_of_supply >= 9999 else
                         str(health.days_of_supply)),
                        (_("ABC class"), (health.abc_class or '-').upper())]
        parts = [Markup('<div class="o_doctor_figures">%s</div>') % Markup('').join(
            Markup('<div><span class="text-muted">%s</span><b>%s</b></div>') % (label, value)
            for label, value in figures)]

        quants = self.env['stock.quant'].sudo().search([
            ('product_id', '=', product.id), ('company_id', '=', company.id),
            ('location_id.usage', 'in', ('internal', 'transit'))], order='location_id')
        rows = [(q.location_id.display_name, q.lot_id.name or '', q.package_id.name or '', qty_text(q.quantity),
                 qty_text(q.reserved_quantity), qty_text(q.quantity - q.reserved_quantity)) for q in quants[:40]]
        parts.append(Markup('<h4>%s</h4>') % _("Where the stock is"))
        parts.append(table([_("Location"), _("Lot"), _("Package"), _("On hand"), _("Reserved"), _("Free")], rows,
                           _("No stock recorded.")))

        states = dict(self.env['stock.move']._fields['state']._description_selection(self.env))
        moves = self.env['stock.move'].sudo().search([
            ('product_id', '=', product.id), ('company_id', '=', company.id),
            ('state', 'not in', ('draft', 'done', 'cancel'))], order='date, id', limit=60)
        out_rows, in_rows = [], []
        for move in moves:
            src_in = move.location_id.usage in ('internal', 'transit')
            dst_in = move.location_dest_id.usage in ('internal', 'transit')
            doc = move.reference or move.picking_id.name or move.display_name
            reserved = sum(move.move_line_ids.mapped('quantity_product_uom'))
            if src_in and not dst_in:
                out_rows.append((doc, fields.Date.to_string(move.date.date()) if move.date else '',
                                 q(move.product_qty), qty_text(reserved), states.get(move.state, move.state)))
            elif dst_in and not src_in:
                in_rows.append((doc, fields.Date.to_string(move.date.date()) if move.date else '',
                                q(move.product_qty), move.location_id.display_name, states.get(move.state, move.state)))
        parts.append(Markup('<h4>%s</h4>') % _("What waits for it"))
        parts.append(table([_("Document"), _("Date"), _("Needed"), _("Reserved"), _("Status")], out_rows,
                           _("Nothing waits for this product.")))
        parts.append(Markup('<h4>%s</h4>') % _("What is coming"))
        parts.append(table([_("Document"), _("Date"), _("Quantity"), _("From"), _("Status")], in_rows,
                           _("Nothing is on the way.")))

        rules = self.env['stock.warehouse.orderpoint'].sudo().search(
            [('product_id', '=', product.id), ('company_id', '=', company.id)])
        triggers = dict(self.env['stock.warehouse.orderpoint']._fields['trigger']._description_selection(self.env))
        rows = [(r.warehouse_id.name, r.location_id.display_name, qty_text(r.product_min_qty),
                 qty_text(r.product_max_qty), triggers.get(r.trigger, r.trigger), r.route_id.name or '')
                for r in rules]
        parts.append(Markup('<h4>%s</h4>') % _("How it is replenished"))
        parts.append(table([_("Warehouse"), _("Location"), _("Min"), _("Max"), _("Trigger"), _("Route")], rows,
                           _("No reordering rule: nothing orders this product by itself.")))
        routes = product.route_ids | product.categ_id.total_route_ids
        sellers = product.seller_ids.filtered(lambda s: not s.company_id or s.company_id == company)
        lines = [_("Routes: %s.", ', '.join(routes.mapped('name')) or _("none on the product or its category"))]
        if sellers:
            lines.append(_("Vendors: %s.", ', '.join(
                '%s (%s %s)' % (s.partner_id.name, s.delay, _("days")) for s in sellers[:5])))
        parts.append(Markup('<p>%s</p>') % Markup('<br/>').join(escape(line) for line in lines))
        return Markup('').join(parts)
