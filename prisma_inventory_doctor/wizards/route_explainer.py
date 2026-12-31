from markupsafe import Markup, escape

from odoo import _, api, fields, models
from odoo.exceptions import UserError

MAX_STEPS = 12


class PrismaDoctorRouteExplainer(models.TransientModel):
    _name = 'prisma.doctor.route.explainer'
    _description = 'Route explainer'

    product_id = fields.Many2one('product.product', required=True, domain=[('type', '=', 'consu')])
    company_id = fields.Many2one('res.company', required=True, default=lambda self: self.env.company)
    warehouse_id = fields.Many2one('stock.warehouse', required=True,
                                   default=lambda self: self.env['stock.warehouse'].search(
                                       [('company_id', '=', self.env.company.id)], limit=1),
                                   domain="[('company_id', '=', company_id)]")
    need = fields.Selection([
        ('deliver', 'A customer order'),
        ('replenish', 'Replenishing the warehouse'),
        ('location', 'Stock needed in a location'),
    ], required=True, default='deliver', string='What needs the product')
    location_id = fields.Many2one('stock.location', string='Location that needs it',
                                  domain="[('usage', 'in', ('internal', 'transit')), ('company_id', 'in', [company_id, False])]")
    route_ids = fields.Many2many('stock.route', string='Route chosen on the order',
                                 help="Leave empty to let Odoo choose, the way it does when nothing is set on the order line.")
    quantity = fields.Float(default=1.0, digits='Product Unit')
    step_ids = fields.One2many('prisma.doctor.route.step', 'explainer_id', readonly=True)
    summary = fields.Html(readonly=True, sanitize=False)
    routes_html = fields.Html(readonly=True, sanitize=False, string='Routes considered')

    @api.onchange('warehouse_id', 'need')
    def _onchange_need(self):
        if self.need == 'replenish' and self.warehouse_id:
            self.location_id = self.warehouse_id.lot_stock_id

    def _start_location(self):
        if self.need == 'deliver':
            return self.env.ref('stock.stock_location_customers')
        if self.need == 'replenish':
            return self.warehouse_id.lot_stock_id
        if not self.location_id:
            raise UserError(_("Choose the location that needs the product."))
        return self.location_id

    def action_explain(self):
        self.ensure_one()
        Rule = self.env['stock.rule'].with_company(self.company_id)
        product = self.product_id.with_company(self.company_id)
        needed = self._start_location()
        values = {
            'warehouse_id': self.warehouse_id,
            'route_ids': self.route_ids,
            'company_id': self.company_id,
        }
        # 1. Walk the pull rules backwards from where the product is needed.
        pulls = []
        note = ''
        location = needed
        seen = set()
        while len(pulls) < MAX_STEPS:
            rule = Rule._get_rule(product, location, values)
            if not rule:
                if not pulls:
                    note = _("No rule found to bring %(product)s to %(location)s. Odoo will show \"No rule has been "
                             "found to replenish\". Add a route to the product or its category, or tick the route "
                             "on the warehouse.", product=product.display_name, location=location.display_name)
                else:
                    note = _("Nothing supplies %(location)s, so the chain waits for stock to arrive there.",
                             location=location.display_name)
                break
            if rule.id in seen:
                note = _("The rules loop back on themselves at %(rule)s. Check the source and destination of the "
                         "rules in this chain.", rule=rule.display_name)
                break
            seen.add(rule.id)
            pulls.append((rule, location, dict(values)))
            if rule.action not in ('pull', 'pull_push') or rule.procure_method == 'make_to_stock':
                break
            if rule.procure_method == 'mts_else_mto':
                free = product.with_context(location=rule.location_src_id.id).free_qty
                if product.uom_id.compare(free, self.quantity) >= 0:
                    break
            location = rule.location_src_id
            values = dict(values, warehouse_id=rule.propagate_warehouse_id or rule.warehouse_id or values['warehouse_id'])
        # 2. Replay them in the order goods move, adding the push steps Odoo 20 creates on the way.
        steps = []
        for rule, target, rule_values in reversed(pulls):
            dest = self._actual_destination(rule, target)
            steps.append(self._step_vals(len(steps) + 1, rule, rule.location_src_id, dest, 'pull'))
            steps += self._push_steps(product, dest, target, rule_values, len(steps))
        self.step_ids.unlink()
        self.write({
            'step_ids': [(0, 0, s) for s in steps],
            'summary': self._summary_html(steps, note),
            'routes_html': self._routes_html(product, needed),
        })
        return {
            'type': 'ir.actions.act_window',
            'res_model': self._name,
            'res_id': self.id,
            'view_mode': 'form',
            'target': 'new',
            'name': _('Route explainer'),
        }

    def _actual_destination(self, rule, target):
        """Where Odoo really sends the goods for this rule (see stock.move location_dest_id)."""
        if rule.action not in ('pull', 'pull_push', 'push'):
            return target
        if rule.location_dest_from_rule or not rule.picking_type_id:
            dest = rule.location_dest_id
        else:
            dest = rule.picking_type_id.default_location_dest_id or rule.location_dest_id
        if target and dest and target._child_of(dest):
            dest = target
        return dest

    def _push_steps(self, product, dest, target, values, offset):
        steps = []
        Rule = self.env['stock.rule'].with_company(self.company_id)
        seen = set()
        while dest and target and not dest._child_of(target) and len(steps) < MAX_STEPS:
            move = self.env['stock.move'].new({'product_id': product.id, 'location_dest_id': dest.id,
                                               'company_id': self.company_id.id})
            rule = Rule._get_push_rule(move, dest, values.get('route_ids') or self.env['stock.route'],
                                       values.get('warehouse_id'))
            if not rule or rule.id in seen:
                break
            seen.add(rule.id)
            new_dest = self._actual_destination(rule, target)
            steps.append(self._step_vals(offset + len(steps) + 1, rule, dest, new_dest, 'push'))
            dest = new_dest
        return steps

    def _vendor(self, product):
        """The vendor Odoo would buy from. Odoo 20 answers with a dictionary of vendor details."""
        seller = product._select_seller(quantity=self.quantity) if hasattr(product, '_select_seller') else False
        if not seller:
            return self.env['res.partner']
        if isinstance(seller, dict):
            return seller.get('partner_id') or self.env['res.partner']
        return seller.partner_id

    def _step_vals(self, sequence, rule, src, dest, kind):
        product = self.product_id
        actions = dict(rule._fields['action']._description_selection(self.env))
        methods = dict(rule._fields['procure_method']._description_selection(self.env))
        why = self._why_route(rule.route_id)
        operation = rule.picking_type_id.display_name or _('no operation type')
        if kind == 'push':
            text = _("Once the goods arrive in %(src)s, Odoo pushes them on to %(dest)s with %(type)s.",
                     src=src.display_name, dest=dest.display_name, type=operation)
        elif rule.action in ('pull', 'pull_push'):
            text = _("Takes the product from %(src)s to %(dest)s with %(type)s.",
                     src=src.display_name, dest=dest.display_name, type=operation)
            if rule.procure_method == 'make_to_stock':
                text += ' ' + _("It uses stock already there and does not ask for more.")
            elif rule.procure_method == 'make_to_order':
                text += ' ' + _("It always asks the step before it for the product.")
            else:
                text += ' ' + _("It uses stock if there is enough, otherwise asks the step before it.")
        elif rule.action == 'buy':
            vendor = self._vendor(product)
            text = _("Creates a request for quotation%(vendor)s.",
                     vendor=(_(" to %s", vendor.name) if vendor else _(" (no vendor is set on the product)")))
        elif rule.action == 'manufacture':
            text = _("Creates a manufacturing order.")
        else:
            text = _("Moves the product from %(src)s to %(dest)s.", src=src.display_name, dest=dest.display_name)
        if dest and dest.usage == 'internal':
            putaway = dest._get_putaway_strategy(product, quantity=self.quantity)
            if putaway and putaway != dest:
                text += ' ' + _("Putaway rules store it in %s.", putaway.display_name)
        if kind == 'pull' and rule.action in ('pull', 'pull_push') and src.usage == 'internal':
            removal = self.env['stock.quant']._get_removal_strategy(product, src)
            text += ' ' + _("Stock is taken out by %s.", (removal or 'fifo').upper())
        return {
            'sequence': sequence,
            'rule_id': rule.id,
            'route_id': rule.route_id.id,
            'action_label': _('Push') if kind == 'push' else actions.get(rule.action, rule.action),
            'procure_label': methods.get(rule.procure_method, '') if kind == 'pull' and rule.action in ('pull', 'pull_push') else '',
            'location_src_id': src.id if rule.action in ('pull', 'pull_push', 'push') else False,
            'location_dest_id': dest.id if dest else False,
            'picking_type_id': rule.picking_type_id.id,
            'route_reason': why,
            'explanation': text,
        }

    def _why_route(self, route):
        product = self.product_id
        if route in self.route_ids:
            return _("chosen on the order")
        if route in product.route_ids:
            return _("set on the product")
        if route in product.categ_id.total_route_ids:
            return _("set on the product category")
        if route in self.warehouse_id.route_ids:
            return _("set on the warehouse")
        if not route.warehouse_selectable and not route.product_selectable:
            return _("applies everywhere")
        return _("found by location")

    def _summary_html(self, steps, note):
        if not steps:
            return Markup('<div class="alert alert-warning mb-0">%s</div>') % note
        Location = self.env['stock.location']
        names = [Location.browse(steps[0]['location_src_id']).display_name or steps[0]['action_label']]
        names += [Location.browse(s['location_dest_id']).display_name for s in steps if s['location_dest_id']]
        flow = Markup(' → ').join(Markup('<b>%s</b>') % name for name in names)
        html = Markup('<p class="mb-1">%s</p><p class="mb-0">%s</p>') % (
            _("%(count)s step(s) to bring %(product)s where it is needed.", count=len(steps),
              product=self.product_id.display_name), flow)
        if note:
            html += Markup('<div class="alert alert-warning mt-2 mb-0">%s</div>') % note
        return html

    def _routes_html(self, product, location):
        Rule = self.env['stock.rule'].sudo()
        candidates = (self.route_ids | product.route_ids | product.categ_id.total_route_ids
                      | self.warehouse_id.route_ids).filtered('active')
        rows = []
        locations = location
        while locations[-1].location_id:
            locations |= locations[-1].location_id
        for route in candidates.sorted('sequence'):
            rules = Rule.search([('route_id', '=', route.id), ('location_dest_id', 'in', locations.ids),
                                 ('action', '!=', 'push')])
            state = _("has a rule for this location") if rules else _("no rule ends in this location")
            rows.append(Markup('<tr><td>%s</td><td>%s</td><td>%s</td><td>%s</td></tr>') % (
                route.name, route.sequence, self._why_route(route), state))
        if not rows:
            return Markup('<p class="text-muted">%s</p>') % _("No route is set on the product, its category or the warehouse.")
        return Markup('<table class="table table-sm"><tr><th>%s</th><th>%s</th><th>%s</th><th>%s</th></tr>%s</table>') % (
            _("Route"), _("Sequence"), _("Why it is considered"), _("Result"), Markup('').join(rows))


class PrismaDoctorRouteStep(models.TransientModel):
    _name = 'prisma.doctor.route.step'
    _description = 'Route explainer step'
    _order = 'sequence'

    explainer_id = fields.Many2one('prisma.doctor.route.explainer', required=True, ondelete='cascade')
    sequence = fields.Integer()
    rule_id = fields.Many2one('stock.rule', string='Rule')
    route_id = fields.Many2one('stock.route', string='Route')
    route_reason = fields.Char('Why this route')
    action_label = fields.Char('Action')
    procure_label = fields.Char('Supply method')
    location_src_id = fields.Many2one('stock.location', string='From')
    location_dest_id = fields.Many2one('stock.location', string='To')
    picking_type_id = fields.Many2one('stock.picking.type', string='Operation')
    explanation = fields.Text()
