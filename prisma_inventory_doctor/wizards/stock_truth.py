from odoo import _, api, fields, models


class PrismaDoctorStockTruth(models.TransientModel):
    _name = 'prisma.doctor.stock.truth'
    _description = 'Stock truth report'

    company_id = fields.Many2one('res.company', required=True, default=lambda self: self.env.company)
    location_id = fields.Many2one('stock.location', string='Location', required=True,
                                  default=lambda self: self.env['stock.warehouse'].search(
                                      [('company_id', '=', self.env.company.id)], limit=1).lot_stock_id,
                                  domain="[('usage', 'in', ('internal', 'view')), ('company_id', 'in', [company_id, False])]",
                                  help="Sub locations are included.")
    product_ids = fields.Many2many('product.product', string='Products',
                                   domain=[('is_storable', '=', True)], help="Leave empty for every product in stock.")
    categ_id = fields.Many2one('product.category', string='Category')
    channel_ids = fields.Many2many('prisma.doctor.channel', string='Sales channels',
                                   domain="[('company_id', '=', company_id)]")
    only_problems = fields.Boolean('Only products with a difference or a problem', default=True)
    line_ids = fields.One2many('prisma.doctor.stock.truth.line', 'report_id')
    channel_line_ids = fields.One2many('prisma.doctor.stock.truth.channel', 'report_id')

    def _compute_display_name(self):
        for report in self:
            report.display_name = _("Stock truth: %s", report.location_id.display_name or '')

    @api.model
    def default_get(self, fields_list):
        res = super().default_get(fields_list)
        if 'channel_ids' in fields_list:
            res['channel_ids'] = [(6, 0, self.env['prisma.doctor.channel'].search(
                [('company_id', '=', self.env.company.id)]).ids)]
        return res

    def _products(self):
        if self.product_ids:
            return self.product_ids
        domain = [('product_id.is_storable', '=', True), ('location_id', 'child_of', self.location_id.id)]
        if self.categ_id:
            domain.append(('product_id.categ_id', 'child_of', self.categ_id.id))
        products = self.env['stock.quant'].search(domain).product_id
        moves = self.env['stock.move'].search([
            ('state', 'not in', ('done', 'cancel', 'draft')), ('product_id.is_storable', '=', True),
            '|', ('location_id', 'child_of', self.location_id.id),
            ('location_dest_id', 'child_of', self.location_id.id)])
        products |= moves.product_id
        if self.categ_id:
            products = products.search([('id', 'in', products.ids), ('categ_id', 'child_of', self.categ_id.id)])
        return products

    def action_run(self):
        self.ensure_one()
        products = self._products().with_context(location=self.location_id.id)
        findings = self.env['prisma.doctor.finding'].search([
            ('scope', '=', 'stock'), ('state', '=', 'open'), ('product_id', 'in', products.ids)])
        causes = {}
        for finding in findings:
            causes.setdefault(finding.product_id.id, []).append(finding.name)
        lines = []
        for product in products:
            on_hand = product.qty_available
            free = product.free_qty
            vals = {
                'product_id': product.id,
                'on_hand': on_hand,
                'reserved': on_hand - free,
                'free': free,
                'incoming': product.incoming_qty,
                'outgoing': product.outgoing_qty,
                'forecast': product.virtual_available,
                'cause': '; '.join(sorted(set(causes.get(product.id, [])))),
            }
            vals['problem'] = bool(vals['cause'] or product.uom_id.compare(on_hand, 0) < 0
                                   or product.uom_id.compare(free, 0) < 0)
            lines.append(vals)
        channel_lines = []
        for channel in self.channel_ids:
            expected = channel._expected_quantities(products)
            published = channel._published_quantities(products)
            for product in products:
                exp = expected.get(product.id, 0.0)
                pub = published.get(product.id) if published is not None else None
                diff = (pub - exp) if pub is not None else 0.0
                channel_lines.append({
                    'channel_id': channel.id,
                    'product_id': product.id,
                    'expected': exp,
                    'published': pub or 0.0,
                    'has_published': pub is not None,
                    'difference': diff,
                    'problem': pub is not None and abs(diff) > 0.00001,
                })
        if self.only_problems:
            problem_products = {l['product_id'] for l in lines if l['problem']} | \
                               {l['product_id'] for l in channel_lines if l['problem']}
            lines = [l for l in lines if l['product_id'] in problem_products]
            channel_lines = [l for l in channel_lines if l['problem']]
        self.line_ids.unlink()
        self.channel_line_ids.unlink()
        self.write({'line_ids': [(0, 0, l) for l in lines],
                    'channel_line_ids': [(0, 0, l) for l in channel_lines]})
        return {
            'type': 'ir.actions.act_window',
            'res_model': self._name,
            'res_id': self.id,
            'view_mode': 'form',
            'target': 'current',
            'name': _('Stock truth'),
        }

    def action_scan(self):
        self.env['prisma.doctor.engine'].scan_stock(self.company_id)
        return self.action_run()


class PrismaDoctorStockTruthLine(models.TransientModel):
    _name = 'prisma.doctor.stock.truth.line'
    _description = 'Stock truth line'
    _order = 'problem desc, product_id'

    report_id = fields.Many2one('prisma.doctor.stock.truth', required=True, ondelete='cascade')
    product_id = fields.Many2one('product.product', readonly=True)
    uom_id = fields.Many2one(related='product_id.uom_id')
    on_hand = fields.Float(digits='Product Unit', readonly=True)
    reserved = fields.Float(digits='Product Unit', readonly=True)
    free = fields.Float('Free to use', digits='Product Unit', readonly=True)
    incoming = fields.Float(digits='Product Unit', readonly=True)
    outgoing = fields.Float(digits='Product Unit', readonly=True)
    forecast = fields.Float(digits='Product Unit', readonly=True)
    cause = fields.Char('Problems found', readonly=True)
    problem = fields.Boolean(readonly=True)

    def action_open_findings(self):
        self.ensure_one()
        action = self.env['ir.actions.act_window']._for_xml_id('prisma_inventory_doctor.action_doctor_finding')
        action['domain'] = [('product_id', '=', self.product_id.id), ('scope', '=', 'stock')]
        action['context'] = {'search_default_open': 1}
        return action

    def action_open_moves(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': self.product_id.display_name,
            'res_model': 'stock.move.line',
            'view_mode': 'list',
            'domain': [('product_id', '=', self.product_id.id), ('state', 'not in', ('done', 'cancel')),
                       ('quantity', '>', 0)],
        }


class PrismaDoctorStockTruthChannel(models.TransientModel):
    _name = 'prisma.doctor.stock.truth.channel'
    _description = 'Stock truth channel line'
    _order = 'problem desc, channel_id, product_id'

    report_id = fields.Many2one('prisma.doctor.stock.truth', required=True, ondelete='cascade')
    channel_id = fields.Many2one('prisma.doctor.channel', readonly=True)
    product_id = fields.Many2one('product.product', readonly=True)
    expected = fields.Float('Should publish', digits='Product Unit', readonly=True)
    published = fields.Float('Last published', digits='Product Unit', readonly=True)
    has_published = fields.Boolean(readonly=True)
    difference = fields.Float(digits='Product Unit', readonly=True)
    problem = fields.Boolean(readonly=True)
