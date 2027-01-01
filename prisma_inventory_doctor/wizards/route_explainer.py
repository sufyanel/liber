from markupsafe import Markup, escape

from odoo import _, api, fields, models
from odoo.exceptions import UserError

from ..models.doctor_engine import qty_text

MAX_STEPS = 12


class PrismaDoctorRouteExplainer(models.TransientModel):
    _name = 'prisma.doctor.route.explainer'
    _description = 'Route explainer'

    need = fields.Selection([
        ('deliver', 'A customer order'),
        ('replenish', 'Replenishing the warehouse'),
        ('location', 'Stock needed in a location'),
        ('transfer', 'An existing transfer'),
    ], required=True, default='deliver', string='What to explain')
    product_id = fields.Many2one('product.product', domain=[('type', '=', 'consu')])
    company_id = fields.Many2one('res.company', required=True, default=lambda self: self.env.company)
    warehouse_id = fields.Many2one('stock.warehouse',
                                   default=lambda self: self.env['stock.warehouse'].search(
                                       [('company_id', '=', self.env.company.id)], limit=1),
                                   domain="[('company_id', '=', company_id)]")
    location_id = fields.Many2one('stock.location', string='Location that needs it',
                                  domain="[('usage', 'in', ('internal', 'transit')), ('company_id', 'in', [company_id, False])]")
    picking_id = fields.Many2one('stock.picking', string='Transfer',
                                 domain="[('company_id', '=', company_id)]")
    route_ids = fields.Many2many('stock.route', string='Route chosen on the order',
                                 help="Leave empty to let Odoo choose, the way it does when nothing is set on the order line.")
    quantity = fields.Float(default=1.0, digits='Product Unit')
    step_ids = fields.One2many('prisma.doctor.route.step', 'explainer_id', readonly=True)
    summary = fields.Html(readonly=True, sanitize=False)
    report_html = fields.Html(readonly=True, sanitize=False)
    routes_html = fields.Html(readonly=True, sanitize=False, string='Routes considered')

    @api.model
    def default_get(self, fields_list):
        res = super().default_get(fields_list)
        ctx = self.env.context
        if ctx.get('active_model') == 'stock.picking' and ctx.get('active_id'):
            picking = self.env['stock.picking'].browse(ctx['active_id'])
            res.update(need='transfer', picking_id=picking.id, company_id=picking.company_id.id)
        elif ctx.get('active_model') in ('product.product', 'product.template') and ctx.get('active_id'):
            record = self.env[ctx['active_model']].browse(ctx['active_id'])
            product = record if record._name == 'product.product' else record.product_variant_ids[:1]
            res['product_id'] = product.id
        return res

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

    def _reopen(self):
        return {'type': 'ir.actions.act_window', 'res_model': self._name, 'res_id': self.id, 'view_mode': 'form',
                'target': 'new', 'name': _('Route explainer')}

    # ------------------------------------------------------------------
    # Explain a product
    # ------------------------------------------------------------------
    def action_explain(self):
        self.ensure_one()
        if self.need == 'transfer':
            if not self.picking_id:
                raise UserError(_("Choose the transfer to explain."))
            self.step_ids.unlink()
            self.write({'report_html': self._transfer_html(self.picking_id), 'summary': False, 'routes_html': False})
            return self._reopen()
        if not self.product_id or not self.warehouse_id:
            raise UserError(_("Choose a product and a warehouse."))
        product = self.product_id.with_company(self.company_id)
        needed = self._start_location()
        values = {'warehouse_id': self.warehouse_id, 'route_ids': self.route_ids, 'company_id': self.company_id}
        pulls, note = self._walk(product, needed, values)
        steps = []
        for rule, target, rule_values in reversed(pulls):
            dest = self._actual_destination(rule, target)
            steps.append(self._step_vals(len(steps) + 1, rule, rule.location_src_id, dest, 'pull'))
            steps += self._push_steps(product, dest, target, rule_values, len(steps))
        # When stock is short: what brings more into the location the first step takes from.
        supply, supply_note, orderpoint = [], '', False
        first_rule = pulls[-1][0] if pulls else False
        source = first_rule.location_src_id if first_rule and first_rule.action in ('pull', 'pull_push') else False
        if source and first_rule.procure_method in ('make_to_stock', 'mts_else_mto'):
            orderpoint = self.env['stock.warehouse.orderpoint'].search([
                ('product_id', '=', product.id), ('location_id', 'parent_of', source.id),
                ('company_id', '=', self.company_id.id)], limit=1)
            if orderpoint:
                op_values = {'warehouse_id': orderpoint.warehouse_id, 'route_ids': orderpoint.route_id,
                             'company_id': self.company_id, 'orderpoint_id': orderpoint}
                supply, supply_note = self._walk(product, orderpoint.location_id, op_values)
        self.step_ids.unlink()
        self.write({
            'step_ids': [(0, 0, s) for s in steps],
            'summary': self._summary_html(steps, note),
            'routes_html': self._routes_html(product, needed, pulls),
            'report_html': self._report_html(product, needed, pulls, steps, note, source, orderpoint, supply,
                                             supply_note),
        })
        return self._reopen()

    def _walk(self, product, location, values):
        """Walk the pull rules backwards from where the product is needed, as Odoo's procurement does."""
        Rule = self.env['stock.rule'].with_company(self.company_id)
        pulls, note, seen = [], '', set()
        while len(pulls) < MAX_STEPS:
            rule = Rule._get_rule(product, location, values)
            if not rule:
                if not pulls:
                    note = _("No rule brings %(product)s to %(location)s. Odoo stops with \"No rule has been found to "
                             "replenish\". Give the product or its category a route with a rule into this location, or "
                             "tick that route on the warehouse.", product=product.display_name,
                             location=location.display_name)
                else:
                    note = _("Nothing brings the product into %(location)s: the chain stops there. If stock is not "
                             "there, the step before waits. A route with a rule into %(location)s (for example from "
                             "another warehouse or a transit location) is missing.", location=location.display_name)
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
        return pulls, note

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

    def _bom(self, product):
        if 'mrp.bom' not in self.env:
            return False
        return self.env['mrp.bom']._bom_find(product, company_id=self.company_id.id).get(product)

    def _step_vals(self, sequence, rule, src, dest, kind):
        product = self.product_id
        actions = dict(rule._fields['action']._description_selection(self.env))
        methods = dict(rule._fields['procure_method']._description_selection(self.env))
        why = self._why_route(rule.route_id, product)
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
            bom = self._bom(product)
            text = _("Creates a manufacturing order%(bom)s.",
                     bom=(_(" with %s", bom.display_name) if bom else _(" without a bill of materials")))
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

    def _why_route(self, route, product=None):
        product = product or self.product_id
        if not route:
            return _("rule without a route")
        if route in self.route_ids:
            return _("chosen on the order")
        if route in product.route_ids:
            return _("set on the product")
        if route in product.categ_id.total_route_ids:
            return _("set on the product category")
        warehouse = self.warehouse_id
        if warehouse and route in warehouse.route_ids:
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

    # ------------------------------------------------------------------
    # The report
    # ------------------------------------------------------------------
    def _flow_html(self, steps, start_label=None):
        Location, Type = self.env['stock.location'], self.env['stock.picking.type']
        boxes = []
        first = steps[0]
        start = Location.browse(first['location_src_id']).display_name if first['location_src_id'] else \
            (start_label or first['action_label'])
        boxes.append(Markup('<span class="rounded-pill px-3 py-2 fw-bold" style="background:#eef2f7;color:#1f2d3d;border:1px solid #c9d3df;">%s</span>') % start)
        for step in steps:
            if not step['location_dest_id']:
                continue
            label = Type.browse(step['picking_type_id']).name or step['action_label']
            boxes.append(Markup('<span class="text-muted small px-1 text-center">%s<br/>→</span>') % label)
            boxes.append(Markup('<span class="rounded-pill px-3 py-2 fw-bold" style="background:#eef2f7;color:#1f2d3d;border:1px solid #c9d3df;">%s</span>')
                         % Location.browse(step['location_dest_id']).display_name)
        return Markup('<div class="d-flex flex-wrap align-items-center gap-2 my-2">%s</div>') % Markup('').join(boxes)

    def _report_html(self, product, needed, pulls, steps, note, source, orderpoint, supply, supply_note):
        uom = product.uom_id
        q = lambda value: '%s %s' % (qty_text(value), uom.name)
        parts = []
        problems = []
        # 1. Verdict
        if not steps:
            parts.append(Markup('<div class="alert alert-danger"><b>%s</b><br/>%s</div>') % (_("Odoo cannot serve this."), note))
        else:
            free = product.with_context(location=source.id).free_qty if source else 0.0
            if source and uom.compare(free, self.quantity) >= 0:
                verdict = _("Ready from stock: %(free)s free in %(source)s covers %(qty)s.", free=q(free),
                            source=source.display_name, qty=q(self.quantity))
                css = 'success'
            elif source:
                verdict = _("Only %(free)s free in %(source)s for %(qty)s needed.", free=q(free),
                            source=source.display_name, qty=q(self.quantity))
                css = 'warning'
            else:
                verdict = _("Every unit is ordered or made for this need (no stock is taken).")
                css = 'info'
            parts.append(Markup('<div class="alert alert-%s mb-2"><b>%s</b> %s</div>') % (
                css, verdict, _("%(count)s step(s) from %(src)s to %(dest)s.", count=len(steps),
                                src=steps[0]['location_src_id'] and self.env['stock.location'].browse(
                                    steps[0]['location_src_id']).display_name or steps[0]['action_label'],
                                dest=needed.display_name)))
            parts.append(self._flow_html(steps))
            if note:
                problems.append(note)
        # 2. Steps
        if steps:
            rows = []
            for step in steps:
                route = self.env['stock.route'].browse(step['route_id'])
                rule = self.env['stock.rule'].browse(step['rule_id'])
                free_txt = ''
                if step['location_src_id']:
                    src = self.env['stock.location'].browse(step['location_src_id'])
                    if src.usage == 'internal':
                        free_txt = _("free there: %s", q(product.with_context(location=src.id).free_qty))
                delay = _("+%s days", rule.delay) if rule.delay else ''
                rows.append(Markup('<tr><td class="text-nowrap">%s</td><td><b>%s</b><br/><span class="text-muted small">'
                                   '%s</span></td><td>%s<div class="small text-muted">%s</div></td>'
                                   '<td class="small text-nowrap">%s<br/>%s</td></tr>') % (
                    step['sequence'], route.name or rule.name, step['route_reason'], step['explanation'],
                    step['procure_label'] or '', free_txt, delay))
            parts.append(Markup('<h5 class="mt-3">%s</h5><table class="table table-sm align-middle"><thead><tr>'
                                '<th>#</th><th>%s</th><th>%s</th><th>%s</th></tr></thead><tbody>%s</tbody></table>') % (
                _("Step by step"), _("Route and why"), _("What happens"), _("Stock and time"), Markup('').join(rows)))
        # 3. When stock is short
        if source:
            parts.append(Markup('<h5 class="mt-3">%s</h5>') % _("When %s runs short", source.display_name))
            if orderpoint:
                trigger = dict(orderpoint._fields['trigger'].selection).get(orderpoint.trigger)
                text = _("Reordering rule %(name)s (min %(min)s, max %(max)s, trigger %(trigger)s) refills it.",
                         name=orderpoint.name, min=q(orderpoint.product_min_qty), max=q(orderpoint.product_max_qty),
                         trigger=trigger)
                if orderpoint.trigger == 'manual':
                    text += ' ' + _("Manual means it waits in Replenishment until someone presses Order.")
                parts.append(Markup('<p>%s</p>') % text)
                if supply:
                    supply_steps = []
                    for rule, target, values in reversed(supply):
                        dest = self._actual_destination(rule, target)
                        supply_steps.append(self._step_vals(len(supply_steps) + 1, rule, rule.location_src_id, dest, 'pull'))
                    parts.append(self._flow_html(supply_steps))
                    parts.append(Markup('<ul>%s</ul>') % Markup('').join(
                        Markup('<li>%s</li>') % s['explanation'] for s in supply_steps))
                    rules = self.env['stock.rule'].browse([r.id for r, _t, _v in supply])
                    try:
                        delays, description = rules.with_context(bypass_global_horizon_days=True)._get_lead_days(
                            product, orderpoint_id=orderpoint)
                        lines = [Markup('<li>%s: %s</li>') % (d[0], d[1]) for d in description if isinstance(d[1], str)]
                        parts.append(Markup('<p class="mb-1"><b>%s</b></p><ul class="small">%s</ul>') % (
                            _("Lead time Odoo counts: %s days", int(delays.get('total_delay', 0))), Markup('').join(lines)))
                        if delays.get('no_vendor_found_delay'):
                            problems.append(_("The Buy rule finds no vendor: Odoo adds 365 days and the purchase cannot "
                                              "be created. Add a vendor on the product's Purchase tab."))
                    except Exception:  # lead days are a bonus, never block the explanation
                        pass
                    for rule, _t, _v in supply:
                        if rule.action == 'manufacture' and not self._bom(product):
                            problems.append(_("The Manufacture rule finds no bill of materials: the order is created "
                                              "without components."))
                if supply_note:
                    problems.append(supply_note)
            else:
                parts.append(Markup('<p>%s</p>') % _(
                    "Nothing refills it automatically: no reordering rule covers %(source)s and this step takes stock "
                    "only. When stock runs out, the delivery waits until someone orders more. Add a reordering rule, "
                    "or use the Replenish on Order (MTO) route so each order triggers its own supply.",
                    source=source.display_name))
        # 4. Problems
        if steps:
            for step in steps:
                ptype = self.env['stock.picking.type'].browse(step['picking_type_id'])
                if ptype and not ptype.active:
                    problems.append(_("Operation type %s is archived.", ptype.display_name))
            vendor_needed = any(r.action == 'buy' for r, _t, _v in pulls)
            if vendor_needed and not self._vendor(product):
                problems.append(_("The chain buys the product but it has no vendor: the purchase cannot be created."))
        if problems:
            parts.append(Markup('<h5 class="mt-3 text-danger">%s</h5><ul>%s</ul>') % (
                _("Problems found"), Markup('').join(Markup('<li>%s</li>') % p for p in dict.fromkeys(problems))))
        return Markup('').join(parts)

    def _routes_html(self, product, location, pulls):
        Rule = self.env['stock.rule'].sudo()
        used = {r.route_id.id for r, _t, _v in pulls}
        first_route = pulls[0][0].route_id if pulls else False
        levels = [
            (self.route_ids, _("chosen on the order")),
            (product.route_ids | product.categ_id.total_route_ids, _("product and category")),
            (self.warehouse_id.route_ids, _("warehouse")),
        ]
        locations = location
        while locations[-1].location_id:
            locations |= locations[-1].location_id
        rows, shown = [], set()
        for level, (routes, label) in enumerate(levels, start=1):
            for route in routes.filtered('active').sorted('sequence'):
                if route.id in shown:
                    continue
                shown.add(route.id)
                rules = Rule.search([('route_id', '=', route.id), ('location_dest_id', 'in', locations.ids),
                                     ('action', '!=', 'push')])
                if route.id in used:
                    state, css = _("used"), 'text-success fw-bold'
                elif not rules:
                    state, css = _("no rule brings stock into %s", location.display_name), 'text-muted'
                elif first_route:
                    state, css = _("has a rule, but %(winner)s comes first (earlier level or lower sequence)",
                                   winner=first_route.name), ''
                else:
                    state, css = _("has a rule"), ''
                rows.append(Markup('<tr><td>%s</td><td>%s. %s</td><td>%s</td><td class="%s">%s</td></tr>') % (
                    route.name, level, label, route.sequence, css, state))
        intro = Markup('<p class="small text-muted">%s</p>') % _(
            "Odoo looks for a rule into the location in this order: routes chosen on the order, then the product and "
            "its category, then the warehouse, then rules without a route. Within a level, the lowest sequence wins.")
        if not rows:
            return intro + Markup('<p class="text-muted">%s</p>') % _(
                "No route is set on the product, its category or the warehouse.")
        return intro + Markup('<table class="table table-sm"><thead><tr><th>%s</th><th>%s</th><th>%s</th><th>%s</th>'
                              '</tr></thead><tbody>%s</tbody></table>') % (
            _("Route"), _("Level"), _("Sequence"), _("Result"), Markup('').join(rows))

    # ------------------------------------------------------------------
    # Explain an existing transfer
    # ------------------------------------------------------------------
    def _transfer_html(self, picking):
        states = dict(self.env['stock.move']._fields['state']._description_selection(self.env))
        methods = dict(self.env['stock.rule']._fields['procure_method']._description_selection(self.env))
        parts = [Markup('<div class="alert alert-info mb-2"><b>%s</b> %s</div>') % (
            picking.name, _("%(type)s from %(src)s to %(dest)s, %(state)s. Origin: %(origin)s.",
                            type=picking.picking_type_id.display_name, src=picking.location_id.display_name,
                            dest=picking.location_dest_id.display_name,
                            state=dict(picking._fields['state']._description_selection(self.env)).get(picking.state),
                            origin=picking.origin or _('none')))]
        rows, problems = [], []
        for move in picking.move_ids[:30]:
            rule = move.rule_id
            created = _("by rule %(rule)s of route %(route)s (%(why)s), supply method %(method)s",
                        rule=rule.name, route=rule.route_id.name or '-', why=self._why_route(rule.route_id, move.product_id),
                        method=methods.get(rule.procure_method, '-')) if rule else _("by hand or by an app, not by a rule")
            before = move.move_orig_ids
            after = move.move_dest_ids
            before_txt = ', '.join('%s (%s)' % (m.reference or '-', states.get(m.state)) for m in before[:5]) or _("none")
            after_txt = ', '.join('%s (%s)' % (m.reference or '-', states.get(m.state)) for m in after[:5]) or _("none")
            if before and all(m.state == 'cancel' for m in before) and move.state not in ('done', 'cancel'):
                problems.append(_("%(product)s: every earlier step is cancelled; this line no longer waits for them and "
                                  "takes stock from %(src)s.", product=move.product_id.display_name,
                                  src=move.location_id.display_name))
            if after and all(m.state == 'cancel' for m in after) and move.state not in ('done', 'cancel'):
                problems.append(_("%(product)s: the next step is cancelled, so the goods will stop in %(dest)s.",
                                  product=move.product_id.display_name, dest=move.location_dest_id.display_name))
            if rule and not rule.active:
                problems.append(_("Rule %s that created a line is archived.", rule.name))
            rows.append(Markup('<tr><td><b>%s</b><br/><span class="small text-muted">%s %s, %s</span></td><td>%s</td>'
                               '<td>%s</td><td>%s</td></tr>') % (
                move.product_id.display_name, move.product_uom_qty, move.uom_id.name, states.get(move.state),
                created, before_txt, after_txt))
        parts.append(Markup('<table class="table table-sm align-middle"><thead><tr><th>%s</th><th>%s</th><th>%s</th>'
                            '<th>%s</th></tr></thead><tbody>%s</tbody></table>') % (
            _("Line"), _("Created"), _("Step before"), _("Step after"), Markup('').join(rows)))
        if picking.picking_type_id.reservation_method == 'manual' and picking.state in ('confirmed', 'waiting'):
            problems.append(_("This operation type reserves manually: nothing is reserved until someone presses Check "
                              "Availability."))
        if problems:
            parts.append(Markup('<h5 class="text-danger">%s</h5><ul>%s</ul>') % (
                _("Problems found"), Markup('').join(Markup('<li>%s</li>') % p for p in problems)))
        return Markup('').join(parts)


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
