"""Checkups beyond transfers: products, lots, locations, orders and setup.

Every check reads what Odoo itself uses to decide (reordering rules and the
rules they find, the scheduler's own error notes, removal dates, counts,
order lines and their stock moves) and says why, with the numbers.
"""
import logging
from datetime import timedelta

from odoo import SUPERUSER_ID, api, fields, models
from odoo.tools import html2plaintext

from .doctor_engine import PARAM, qty_text

_logger = logging.getLogger(__name__)

AREAS = ('product', 'valuation', 'lot', 'location', 'order', 'setup')
OPEN_MOVE_STATES = ('waiting', 'confirmed', 'partially_available', 'assigned')
RANK = {'blocker': 0, 'warning': 1, 'info': 2, 'ok': 3}


class PrismaDoctorEngine(models.AbstractModel):
    _inherit = 'prisma.doctor.engine'

    # ------------------------------------------------------------------
    # Entry points
    # ------------------------------------------------------------------
    @api.model
    def _valuation_due(self):
        """Odoo's valuation is expensive on large databases: read it at most once a day unless asked."""
        last = self._param('last_valuation_scan', '')
        if not last:
            return True
        try:
            return fields.Datetime.now() - fields.Datetime.to_datetime(last) >= timedelta(hours=20)
        except ValueError:
            return True

    @api.model
    def scan_areas(self, companies=None, areas=AREAS, force=True):
        companies = companies or self.env.companies
        self.env['prisma.doctor.check']._refresh_applicable()
        if self.env.context.get('prisma_doctor_stats_cache') is None:
            self = self.with_context(prisma_doctor_stats_cache={})
        total = 0
        if 'valuation' in areas and not force and not self._valuation_due():
            areas = tuple(a for a in areas if a != 'valuation')
        for area in areas:
            checks = self._active_checks(area)
            results = []
            for code in checks:
                method = getattr(self, '_%s_%s' % (area, code), None)
                if not method:
                    continue
                try:
                    with self.env.cr.savepoint():
                        found = method(companies) or []
                except Exception:  # a broken check must never stop the others
                    _logger.exception("Inventory Doctor check %s failed", code)
                    continue
                for res in found:
                    res['code'] = code
                results += found
            self._store_area_findings(area, results, checks, companies)
            if area == 'valuation':
                self.env['ir.config_parameter'].sudo().set_str(PARAM + 'last_valuation_scan',
                                                               fields.Datetime.to_string(fields.Datetime.now()))
            total += len(results)
        return total

    @api.model
    def scan_everything(self, companies=None):
        companies = companies or self.env['res.company'].search([])
        self = self.with_context(prisma_doctor_stats_cache={})
        self.scan_stock(companies)
        self.scan_areas(companies)
        self.env['prisma.doctor.case'].sudo()._rebuild(companies)
        self.env['prisma.doctor.product.health'].sudo()._checkup(companies)
        self.env['prisma.doctor.vitals'].sudo()._store(companies)
        return True

    def _store_area_findings(self, area, results, checks, companies):
        Finding = self.env['prisma.doctor.finding'].sudo()
        now = fields.Datetime.now()
        previous = Finding.search([('scope', '=', area), ('state', 'in', ('open', 'ignored')),
                                   ('company_id', 'in', companies.ids)])

        def key(check_id, vals):
            return (check_id, vals.get('product_id') or False, vals.get('location_id') or False,
                    vals.get('lot_id') or False, vals.get('res_model') or False, vals.get('res_id') or False,
                    vals.get('move_id') or False)

        def key_of(f):
            return key(f.check_id.id, {'product_id': f.product_id.id, 'location_id': f.location_id.id,
                                       'lot_id': f.lot_id.id, 'res_model': f.res_model, 'res_id': f.res_id,
                                       'move_id': f.move_id.id})

        ignored = {key_of(f) for f in previous if f.state == 'ignored'}
        open_by_key = {key_of(f): f for f in previous if f.state == 'open'}
        to_create = []
        seen = set()
        for res in results:
            check = checks[res['code']]
            k = key(check.id, res)
            if k in ignored or k in seen:
                continue
            seen.add(k)
            fix = self._pick_cure(res['code'], res)
            vals = {
                'check_id': check.id,
                'severity': res.get('severity') or check.severity,
                'message': res['message'],
                'facts': res.get('facts') or False,
                'cause': res.get('cause') or False,
                'impact': res.get('impact') or False,
                'action_text': res.get('action') or False,
                'verdict': res.get('verdict') or False,
                'product_id': res.get('product_id') or False,
                'location_id': res.get('location_id') or False,
                'lot_id': res.get('lot_id') or False,
                'quant_id': res.get('quant_id') or False,
                'move_id': res.get('move_id') or False,
                'res_model': res.get('res_model') or False,
                'res_id': res.get('res_id') or False,
                'record_name': res.get('record_name') or False,
                'fix_id': fix.id if fix else False,
                'quantity': res.get('quantity') or 0.0, 'value': res.get('value') or 0.0,
                'cure_value': res.get('cure_value') or 0.0,
                'company_id': res.get('company_id') or self.env.company.id,
                'related_picking_ids': [(6, 0, res.get('related_picking_ids', []))],
            }
            ledger = [(0, 0, dict(line, sequence=i)) for i, line in enumerate(res.get('ledger', []))]
            suggestions = [(0, 0, s) for s in res.get('suggestions', [])]
            existing = open_by_key.pop(k, None)
            if existing:
                existing.ledger_ids.unlink()
                existing.suggestion_ids.unlink()
                existing.write(dict({f: v for f, v in vals.items() if f not in ('check_id', 'company_id')},
                                    ledger_ids=ledger, suggestion_ids=suggestions))
            else:
                to_create.append(dict(vals, ledger_ids=ledger, suggestion_ids=suggestions))
        for gone in open_by_key.values():
            gone.write({'state': 'solved', 'solved_on': now})
        Finding.create(to_create)

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------
    def _company_domain(self, companies, field='company_id'):
        return ['|', (field, '=', False), (field, 'in', companies.ids)]

    def _q(self, value, uom):
        return '%s %s' % (qty_text(value), uom.name)

    def _internal_location_ids(self, company):
        return self.env['stock.location'].sudo().search(
            [('usage', '=', 'internal'), ('company_id', '=', company.id)]).ids

    def _orderpoint_text(self, orderpoint):
        trigger = dict(orderpoint._fields['trigger'].selection).get(orderpoint.trigger)
        return self.env._("Reordering rule %(name)s for %(location)s: min %(min)s, max %(max)s, trigger %(trigger)s.",
                          name=orderpoint.name, location=orderpoint.location_id.display_name,
                          min=qty_text(orderpoint.product_min_qty), max=qty_text(orderpoint.product_max_qty),
                          trigger=trigger)

    # ------------------------------------------------------------------
    # Products and replenishment
    # ------------------------------------------------------------------
    def _product_replenish_failed(self, companies):
        """Odoo's scheduler leaves a warning activity on the product when a reordering rule fails."""
        t = self.env._
        warning = self.env.ref('mail.mail_activity_data_warning', raise_if_not_found=False)
        if not warning:
            return []
        activities = self.env['mail.activity'].sudo().search([
            ('res_model', '=', 'product.template'), ('activity_type_id', '=', warning.id),
            ('create_uid', '=', SUPERUSER_ID)])
        notes = {}
        for activity in activities:
            template = self.env['product.template'].sudo().browse(activity.res_id).exists()
            if not template or (template.company_id and template.company_id not in companies):
                continue
            notes.setdefault(template, []).append(activity)
        res = []
        for template, acts in notes.items():
            text = '\n'.join(html2plaintext(a.note or '').strip() for a in acts)
            lowered = text.lower()
            if 'no rule has been found' in lowered:
                cause = t("Odoo looked for a rule that brings this product into the location and found none. It "
                          "searches the routes of the reordering rule, of the product, of its category and of the "
                          "warehouse, in that order.")
                action = t("Open the Route explainer for this product and location, then give the product or its "
                           "category the route it needs (Buy, Manufacture or a resupply route).")
            elif 'no matching vendor price' in lowered:
                cause = t("The Buy rule needs a vendor line on the product for this company that is valid today, "
                          "with the minimum quantity reached.")
                action = t("Add or correct the vendor on the product's Purchase tab (company, dates, minimum "
                           "quantity).")
            elif 'no source location defined' in lowered:
                cause = t("The rule Odoo found takes stock from a location, but its source location is empty.")
                action = t("Set the source location on the rule (Inventory, Configuration, Rules).")
            else:
                cause = t("Odoo's scheduler could not create the replenishment and left this note on the product.")
                action = t("Read the note, correct the product or the rule it names, then mark the activity done.")
            product = template.product_variant_ids[:1]
            res.append({
                'message': t("%(product)s: Odoo could not replenish it.", product=template.display_name),
                'facts': t("Odoo's note, %(date)s: %(note)s", date=self._date_text(acts[0].create_date), note=text),
                'cause': cause,
                'impact': t("Nothing is ordered for this product. The reordering rule fails again at every "
                            "scheduler run until this is corrected."),
                'action': action,
                'product_id': product.id, 'res_model': 'product.template', 'res_id': template.id,
                'record_name': template.display_name,
                'company_id': (template.company_id or self.env.company).id, 'fix': 'open_record',
            })
        return res

    def _product_no_supply(self, companies):
        """Reordering rules Odoo itself flags: no rule found, Buy without vendor, Manufacture without bill."""
        t = self.env._
        res = []
        orderpoints = self.env['stock.warehouse.orderpoint'].sudo().search(
            [('company_id', 'in', companies.ids), ('product_id.active', '=', True)])
        for op in orderpoints.filtered('show_supply_warning'):
            actions = set(op.rule_ids.mapped('action'))
            if not op.rule_ids:
                message = t("%(product)s: the reordering rule finds no route to bring stock in.",
                            product=op.product_id.display_name)
                cause = t("Odoo looks for a rule into %(location)s in the routes of the reordering rule, the product, "
                          "its category and the warehouse. None of them has one.", location=op.location_id.display_name)
                action = t("Set a route on the reordering rule or on the product (Buy, Manufacture or resupply).")
            elif 'buy' in actions:
                message = t("%(product)s: the reordering rule buys it, but the product has no vendor.",
                            product=op.product_id.display_name)
                cause = t("The Buy rule creates purchase orders from the vendor list of the product; it is empty for "
                          "this company and no purchase was ever confirmed for it.")
                action = t("Add a vendor on the product's Purchase tab.")
            else:
                message = t("%(product)s: the reordering rule manufactures it, but there is no bill of materials.",
                            product=op.product_id.display_name)
                cause = t("The Manufacture rule creates manufacturing orders from a bill of materials; the product "
                          "has none.")
                action = t("Create the bill of materials, or choose another route on the reordering rule.")
            res.append({
                'message': message,
                'facts': '\n'.join([self._orderpoint_text(op), t("Rules found: %(rules)s.", rules=', '.join(
                    op.rule_ids.mapped('display_name')) or t('none'))]),
                'cause': cause,
                'impact': t("When the forecast drops below the minimum, Odoo cannot create the replenishment and "
                            "leaves a warning on the product instead."),
                'action': action,
                'product_id': op.product_id.id, 'location_id': op.location_id.id,
                'res_model': 'stock.warehouse.orderpoint', 'res_id': op.id, 'record_name': op.name,
                'company_id': op.company_id.id, 'fix': 'open_record',
            })
        return res

    def _product_order_waiting(self, companies):
        """Manual reordering rules that already ask for an order."""
        t = self.env._
        res = []
        orderpoints = self.env['stock.warehouse.orderpoint'].sudo().search(
            [('company_id', 'in', companies.ids), ('trigger', '=', 'manual'), ('qty_to_order', '>', 0),
             ('product_id.active', '=', True)])
        for op in orderpoints:
            uom = op.product_id.uom_id
            if uom.compare(op.qty_forecast, op.product_min_qty) >= 0:
                continue
            res.append({
                'message': t("%(product)s: %(qty)s to order in %(location)s, waiting for someone to order it.",
                             product=op.product_id.display_name, qty=self._q(op.qty_to_order, uom),
                             location=op.warehouse_id.name),
                'facts': '\n'.join([self._orderpoint_text(op), t(
                    "On hand %(on_hand)s, forecast %(forecast)s, below the minimum.",
                    on_hand=self._q(op.qty_on_hand, uom), forecast=self._q(op.qty_forecast, uom))]),
                'cause': t("The rule's trigger is Manual: Odoo lists it in Replenishment but orders only when "
                           "someone presses Order. The scheduler skips manual rules."),
                'impact': t("Demand that counts on this stock stays unreserved until it is ordered and received."),
                'action': t("Open Inventory, Operations, Replenishment and press Order, or set the trigger to Auto."),
                'product_id': op.product_id.id, 'location_id': op.location_id.id,
                'res_model': 'stock.warehouse.orderpoint', 'res_id': op.id, 'record_name': op.name,
                'company_id': op.company_id.id, 'fix': 'order_now', 'quantity': op.qty_to_order,
            })
        return res

    def _product_shortage(self, companies):
        """Confirmed demand higher than stock plus confirmed supply, per warehouse."""
        t = self.env._
        res = []
        Move = self.env['stock.move'].sudo()
        for company in companies:
            warehouses = self.env['stock.warehouse'].sudo().search([('company_id', '=', company.id)])
            if not warehouses:
                continue
            groups = Move._read_group([
                ('company_id', '=', company.id), ('state', 'in', OPEN_MOVE_STATES),
                ('location_id.usage', 'in', ('internal', 'transit')), ('product_id.is_storable', '=', True),
                ('location_dest_id.usage', 'not in', ('internal', 'transit')),
            ], ['product_id'])
            products = self.env['product.product'].browse([p.id for (p,) in groups])
            if not products:
                continue
            manual = self.env['stock.warehouse.orderpoint'].sudo().search(
                [('company_id', '=', company.id), ('product_id', 'in', products.ids), ('trigger', '=', 'manual'),
                 ('qty_to_order', '>', 0)])
            manual_keys = {(op.product_id.id, op.warehouse_id.id) for op in manual}
            rules = self.env['stock.warehouse.orderpoint'].sudo().search(
                [('company_id', '=', company.id), ('product_id', 'in', products.ids)])
            failures = {}
            warning = self.env.ref('mail.mail_activity_data_warning', raise_if_not_found=False)
            if warning:
                for act in self.env['mail.activity'].sudo().search([
                        ('res_model', '=', 'product.template'), ('activity_type_id', '=', warning.id),
                        ('create_uid', '=', SUPERUSER_ID), ('res_id', 'in', products.product_tmpl_id.ids)]):
                    failures.setdefault(act.res_id, html2plaintext(act.note or '').strip())
            draft_rfq = {}
            if 'purchase.order.line' in self.env:
                for line in self.env['purchase.order.line'].sudo().search([
                        ('product_id', 'in', products.ids), ('order_id.state', 'in', ('draft', 'sent')),
                        ('company_id', '=', company.id)]):
                    draft_rfq.setdefault(line.product_id.id, []).append(line)
            for wh in warehouses:
                ctx_products = products.with_context(warehouse_id=wh.id, allowed_company_ids=[company.id])
                for product in ctx_products:
                    uom = product.uom_id
                    if uom.compare(product.virtual_available, 0) >= 0 or (product.id, wh.id) in manual_keys:
                        continue
                    if uom.is_zero(product.outgoing_qty):
                        continue
                    op = rules.filtered(lambda r, p=product, w=wh: r.product_id == p and r.warehouse_id == w)[:1]
                    facts = [t("In %(wh)s: on hand %(on_hand)s, coming in %(incoming)s, going out %(outgoing)s, "
                               "forecast %(forecast)s.", wh=wh.name, on_hand=self._q(product.qty_available, uom),
                               incoming=self._q(product.incoming_qty, uom),
                               outgoing=self._q(product.outgoing_qty, uom),
                               forecast=self._q(product.virtual_available, uom))]
                    if op:
                        facts.append(self._orderpoint_text(op))
                    rfqs = draft_rfq.get(product.id, [])
                    short = -product.virtual_available
                    rfq_qty = sum(line.uom_id._compute_quantity(line.product_qty, uom) for line in rfqs)
                    if rfqs:
                        facts.append(t("Draft requests for quotation: %(list)s, together %(qty)s.", list=', '.join(
                            '%s (%s)' % (line.order_id.name, qty_text(line.product_qty)) for line in rfqs[:6]),
                            qty=self._q(rfq_qty, uom)))
                    failure = failures.get(product.product_tmpl_id.id)
                    cure = {'fix': 'order_now', 'quantity': short}
                    if failure:
                        cure = {'fix': 'open_record', 'keep_fix': True, 'quantity': short,
                                'res_model': 'product.template', 'res_id': product.product_tmpl_id.id,
                                'record_name': product.display_name}
                        facts.append(t("Odoo's scheduler note: %(note)s", note=failure))
                        cause = t("Odoo tries to replenish it but fails, so nothing is ordered: %(note)s",
                                  note=failure.splitlines()[0])
                        action = t("Correct what the note names (usually the product's routes or vendor), then "
                                   "order %(qty)s from Replenishment.", qty=self._q(short, uom))
                    elif rfqs:
                        cure = {'fix': 'open_record', 'keep_fix': True, 'quantity': short,
                                'res_model': 'purchase.order', 'res_id': rfqs[0].order_id.id,
                                'record_name': rfqs[0].order_id.name}
                        cause = t("Requests for quotation exist, but Odoo counts only confirmed purchase orders in "
                                  "the forecast. Until they are confirmed, nothing is coming in for them.")
                        action = (t("Confirm the requests for quotation; they cover the shortage.")
                                  if uom.compare(rfq_qty, short) >= 0 else
                                  t("Confirm the requests for quotation and order the remaining %(qty)s.",
                                    qty=self._q(short - rfq_qty, uom)))
                    elif op:
                        cause = t("A reordering rule exists, yet the forecast is below zero: the scheduler has not run "
                                  "since the demand arrived, or it failed (see 'Odoo could not replenish it').")
                        action = t("Open Replenishment and press Order now, then check the rule's route and vendor.")
                    else:
                        cause = t("Confirmed demand (deliveries, components for manufacturing) is higher than stock "
                                  "plus confirmed supply, and no reordering rule orders the difference.")
                        action = t("Order %(qty)s now from Replenishment, or add a reordering rule so Odoo orders it "
                                   "by itself.", qty=self._q(-product.virtual_available, uom))
                    res.append({
                        'message': t("%(product)s: %(qty)s short in %(wh)s for orders already confirmed.",
                                     product=product.display_name, qty=self._q(-product.virtual_available, uom),
                                     wh=wh.name),
                        'facts': '\n'.join(facts), 'cause': cause,
                        'impact': t("The last orders in Odoo's reservation order cannot be reserved and wait; "
                                    "customers and production get their goods late."),
                        'action': action,
                        'product_id': product.id, 'location_id': wh.lot_stock_id.id,
                        'res_model': 'stock.warehouse', 'res_id': wh.id, 'record_name': wh.name,
                        'company_id': company.id, **cure,
                    })
        return res

    def _product_archived_stock(self, companies):
        t = self.env._
        res = []
        Quant = self.env['stock.quant'].sudo().with_context(active_test=False)
        groups = Quant._read_group([
            ('product_id.active', '=', False), ('location_id.usage', '=', 'internal'),
            ('company_id', 'in', companies.ids), ('quantity', '!=', 0)],
            ['product_id', 'company_id'], ['quantity:sum'])
        for product, company, quantity in groups:
            res.append({
                'message': t("%(product)s is archived but still has %(qty)s in stock.",
                             product=product.display_name, qty=self._q(quantity, product.uom_id)),
                'facts': t("Stock of the archived product in internal locations: %(qty)s.",
                           qty=self._q(quantity, product.uom_id)),
                'cause': t("Archiving hides a product from lists and new orders; it does not remove its stock."),
                'impact': t("The stock still counts in the valuation, but nobody sees it in product lists and it "
                            "cannot be sold or used."),
                'action': t("Unarchive the product and sell or scrap the stock, or set it to zero with an inventory "
                            "adjustment before archiving again."),
                'product_id': product.id, 'company_id': company.id,
            })
        return res

    def _product_cost_zero(self, companies):
        t = self.env._
        res = []
        Quant = self.env['stock.quant'].sudo()
        for company in companies:
            groups = Quant._read_group([
                ('location_id.usage', '=', 'internal'), ('company_id', '=', company.id),
                ('product_id.is_storable', '=', True)], ['product_id'], ['quantity:sum'])
            for product, quantity in groups:
                product = product.with_company(company)
                uom = product.uom_id
                if uom.compare(quantity, 0) <= 0 or product.standard_price:
                    continue
                code = product.categ_id.with_company(company).property_cost_method
                method = dict(product.categ_id._fields['property_cost_method'].selection).get(code)
                if code == 'standard':
                    cause = t("With Standard Price, Odoo values stock and the cost of what is delivered at the cost "
                              "set on the product, and that cost is 0.")
                else:
                    cause = t("With %(method)s, the cost comes from the price of receipts. Stock that came in by a "
                              "count or a receipt without a price keeps cost 0.", method=method)
                res.append({
                    'message': t("%(product)s: %(qty)s in stock valued at zero.", product=product.display_name,
                                 qty=self._q(quantity, uom)),
                    'facts': t("Cost on the product: 0. Costing method of %(categ)s: %(method)s.",
                               categ=product.categ_id.display_name, method=method),
                    'cause': cause,
                    'impact': t("The stock is worth nothing in the valuation, and margins on sales of it are "
                                "overstated."),
                    'action': t("Set the cost on the product (General Information tab)."),
                    'product_id': product.id, 'company_id': company.id,
                    'res_model': 'product.template', 'res_id': product.product_tmpl_id.id,
                    'record_name': product.display_name, 'fix': 'open_record',
                })
        return res

    # ------------------------------------------------------------------
    # Stock value and accounting (Odoo 20 valuation)
    # ------------------------------------------------------------------
    def _valuation_vs_accounting(self, companies):
        """The figures of Odoo's Inventory Valuation report: Inventory value against the accounting balance."""
        t = self.env._
        res = []
        for company in companies:
            if not hasattr(company, 'get_inventory_accounting_value') or 'stock.move' not in self.env:
                continue
            company = company.with_company(company)
            sides = self._inventory_gap(company)
            if not sides:
                continue
            inventory, accounting = sides
            last = company._get_last_closing_date() if hasattr(company, '_get_last_closing_date') else False
            last_text = self._date_text(last) if last and getattr(last, 'year', 1) > 1 else t('never')
            currency = company.currency_id
            for account in inventory.keys() | accounting.keys():
                in_stock, in_books = inventory.get(account, 0.0), accounting.get(account, 0.0)
                diff = in_stock - in_books
                if currency.is_zero(diff):
                    continue
                mode = dict(company._fields['inventory_valuation'].selection).get(company.inventory_valuation, '-')
                res.append({
                    'message': t("%(account)s: the Inventory app values stock at %(stock)s, the accounting shows "
                                 "%(books)s.", account=account.display_name, stock=currency.format(in_stock),
                                 books=currency.format(in_books)),
                    'facts': t("Difference %(diff)s. Valuation: %(mode)s. Last posted closing: %(last)s.",
                               diff=currency.format(diff), mode=mode, last=last_text),
                    'cause': t("In Odoo 20 the accounting follows the Inventory app only when a closing entry is posted "
                               "(and, with Perpetual, when bills and invoices are posted). A difference right after a "
                               "closing comes from journal entries written by hand on the valuation account, stock in "
                               "archived locations or of archived products, or moves revalued after the closing."),
                    'impact': t("The balance sheet does not show the stock you hold."),
                    'action': t("Open Accounting, Review, Inventory Valuation, press Generate Entry and post it. If a "
                                "difference stays, look for manual entries on %(account)s and for stock in archived "
                                "locations (see their findings).", account=account.display_name),
                    'res_model': 'res.company', 'res_id': company.id, 'record_name': account.display_name,
                    'company_id': company.id,
                })
        return res

    def _valuation_value_sign(self, companies):
        """Value left with no stock, negative value with stock, negative average cost."""
        t = self.env._
        res = []
        Product = self.env['product.product'].sudo()
        if 'total_value' not in Product._fields:
            return res
        for company in companies:
            ctx = Product.with_context(allowed_company_ids=[company.id]).with_company(company)
            products = ctx.search([('is_storable', '=', True), '|', ('company_id', '=', False),
                                   ('company_id', '=', company.id)])
            currency = company.currency_id
            values = self._product_values(company)
            for start in range(0, len(products), 300):
                for product in products[start:start + 300]:
                    figures = values.get(product.id)
                    if not figures:
                        continue
                    qty, value, avg = figures['qty'], figures['value'], figures['avg']
                    uom = product.uom_id
                    if uom.is_zero(qty) and not currency.is_zero(value):
                        message = t("%(product)s: no stock, but a value of %(value)s remains.",
                                    product=product.display_name, value=currency.format(value))
                        cause = t("Value stays when moves out were valued differently from moves in: stock sold "
                                  "below zero and received later, a cost changed while stock was zero, or a "
                                  "landed cost added after the goods left.")
                    elif uom.compare(qty, 0) > 0 and currency.compare_amounts(value, 0) < 0:
                        message = t("%(product)s: %(qty)s in stock valued at %(value)s, below zero.",
                                    product=product.display_name, qty=self._q(qty, uom), value=currency.format(value))
                        cause = t("A negative value with stock on hand comes from deliveries valued at a cost higher "
                                  "than what came in, usually after stock went below zero.")
                    elif currency.compare_amounts(avg, 0) < 0:
                        message = t("%(product)s: the average cost is negative (%(avg)s).",
                                    product=product.display_name, avg=currency.format(avg))
                        cause = t("With Average cost, receiving into negative stock or returns at another cost can "
                                  "push the average below zero.")
                    else:
                        continue
                    res.append({
                        'message': message,
                        'facts': t("On hand %(qty)s, value %(value)s, average cost %(avg)s, cost on the product "
                                   "%(cost)s, costing method %(method)s.", qty=self._q(qty, uom),
                                   value=currency.format(value), avg=currency.format(avg),
                                   cost=currency.format(product.standard_price),
                                   method=dict(product._fields['cost_method'].selection).get(product.cost_method)),
                        'cause': cause,
                        'impact': t("The valuation, the cost of goods sold and the margins of this product are wrong "
                                    "until it is corrected."),
                        'action': t("Open Inventory, Reporting, Average cost audit (or the product's valuation) to see "
                                    "which move changed it, then correct the value of that move or the product cost."),
                        'product_id': product.id, 'company_id': company.id,
                        'res_model': 'product.template', 'res_id': product.product_tmpl_id.id,
                        'record_name': product.display_name, 'fix': 'open_record',
                    })
        return res

    def _valuation_receipt_no_value(self, companies):
        """Receipts valued at zero pull the average cost down (FIFO and Average cost)."""
        t = self.env._
        Move = self.env['stock.move'].sudo()
        if 'value' not in Move._fields or 'is_in' not in Move._fields:
            return []
        since = fields.Datetime.now() - timedelta(days=self._param('valuation_days', 90))
        moves = Move.search([('state', '=', 'done'), ('is_in', '=', True), ('company_id', 'in', companies.ids),
                             ('date', '>=', since), ('product_id.is_storable', '=', True), ('quantity', '>', 0)],
                            limit=2000)
        res = []
        for move in moves:
            product = move.product_id.with_company(move.company_id)
            if product.cost_method not in ('fifo', 'average') or not move.company_id.currency_id.is_zero(move.value):
                continue
            res.append({
                'message': t("%(ref)s: %(qty)s of %(product)s came in valued at zero.", ref=move.reference or move.display_name,
                             qty=self._q(move.quantity, move.uom_id), product=product.display_name),
                'facts': t("Done on %(date)s from %(src)s. Costing method %(method)s; cost now %(cost)s.",
                           date=self._date_text(move.date), src=move.location_id.display_name,
                           method=dict(product._fields['cost_method'].selection).get(product.cost_method),
                           cost=move.company_id.currency_id.format(product.standard_price)),
                'cause': t("The receipt had no price: a purchase line at zero, a receipt not linked to a purchase, or "
                           "a count that added stock while the product cost was zero."),
                'impact': t("With FIFO and Average cost, these units enter at zero and lower the cost of what is "
                            "delivered later."),
                'action': t("If the goods had a price, correct the value of this move (open it in the valuation "
                            "report) or the purchase line, then check the product cost."),
                'product_id': product.id, 'move_id': move.id, 'company_id': move.company_id.id,
                'res_model': 'stock.move', 'res_id': move.id, 'record_name': move.reference or move.display_name,
            })
        return res

    # ------------------------------------------------------------------
    # Lots and expiry
    # ------------------------------------------------------------------
    def _expiry_quants(self, companies):
        Quant = self.env['stock.quant'].sudo()
        if 'removal_date' not in Quant._fields:
            return Quant
        return Quant.search([('location_id.usage', '=', 'internal'), ('company_id', 'in', companies.ids),
                             ('quantity', '>', 0), ('lot_id', '!=', False),
                             ('product_id.use_expiration_date', '=', True)])

    def _lot_expired(self, companies):
        t = self.env._
        now = fields.Datetime.now()
        res = []
        for quant in self._expiry_quants(companies):
            lot = quant.lot_id
            limit = lot.removal_date or lot.expiration_date
            if not limit or limit > now:
                continue
            uom = quant.product_id.uom_id
            res.append({
                'message': t("Lot %(lot)s of %(product)s in %(location)s: %(qty)s past its removal date.",
                             lot=lot.name, product=quant.product_id.display_name,
                             location=quant.location_id.display_name, qty=self._q(quant.quantity, uom)),
                'facts': t("Expiration date %(exp)s, removal date %(rem)s. Reserved on open transfers: %(res)s.",
                           exp=self._date_text(lot.expiration_date) or '-', rem=self._date_text(lot.removal_date) or '-',
                           res=self._q(quant.reserved_quantity, uom)),
                'cause': t("Once the removal date has passed, Odoo no longer reserves the lot and leaves it out of "
                           "the product's on hand quantity, but the stock record stays in the location."),
                'impact': t("Deliveries cannot use it, the location still shows it, and it is still valued."),
                'action': t("Scrap it, or move it to a quarantine location. If the date is wrong, correct it on the "
                            "lot."),
                'product_id': quant.product_id.id, 'location_id': quant.location_id.id, 'lot_id': lot.id,
                'quant_id': quant.id, 'company_id': quant.company_id.id,
            })
        return res

    def _lot_alert(self, companies):
        t = self.env._
        now = fields.Datetime.now()
        res = []
        for quant in self._expiry_quants(companies):
            lot = quant.lot_id
            limit = lot.removal_date or lot.expiration_date
            if not lot.alert_date or lot.alert_date > now or (limit and limit <= now):
                continue
            res.append({
                'message': t("Lot %(lot)s of %(product)s in %(location)s reaches its removal date on %(date)s.",
                             lot=lot.name, product=quant.product_id.display_name,
                             location=quant.location_id.display_name, date=self._date_text(limit) or '-'),
                'facts': t("Alert date %(alert)s, %(qty)s in stock.", alert=self._date_text(lot.alert_date),
                           qty=self._q(quant.quantity, quant.product_id.uom_id)),
                'cause': t("The alert date set on the product warns before the lot can no longer be used."),
                'impact': t("After the removal date Odoo stops reserving it."),
                'action': t("Use or sell this lot first. First Expiry First Out on the location makes Odoo reserve "
                            "it first."),
                'product_id': quant.product_id.id, 'location_id': quant.location_id.id, 'lot_id': lot.id,
                'quant_id': quant.id, 'company_id': quant.company_id.id,
            })
        return res

    # ------------------------------------------------------------------
    # Locations and counts
    # ------------------------------------------------------------------
    def _location_count_outdated(self, companies):
        t = self.env._
        res = []
        quants = self.env['stock.quant'].sudo().search([
            ('inventory_quantity_set', '=', True), ('company_id', 'in', companies.ids),
            ('location_id.usage', 'in', ('internal', 'transit'))])
        for quant in quants.filtered('is_outdated'):
            uom = quant.product_id.uom_id
            res.append({
                'message': t("%(product)s in %(location)s: stock moved after it was counted.",
                             product=quant.product_id.display_name, location=quant.location_id.display_name),
                'facts': t("Counted %(counted)s, now on hand %(on_hand)s.", counted=self._q(quant.inventory_quantity, uom),
                           on_hand=self._q(quant.quantity, uom)),
                'cause': t("Applying a count sets the quantity to what was counted. Moves done after the count are "
                           "not in the counted figure."),
                'impact': t("Applying it now would overwrite those moves and make the stock wrong."),
                'action': t("Count again, or clear the count, then apply."),
                'product_id': quant.product_id.id, 'location_id': quant.location_id.id,
                'lot_id': quant.lot_id.id, 'quant_id': quant.id, 'company_id': quant.company_id.id,
                'fix': 'open_stock',
            })
        return res

    def _location_count_pending(self, companies):
        t = self.env._
        days = self._param('count_pending_days', 7)
        limit = fields.Datetime.now() - timedelta(days=days)
        Quant = self.env['stock.quant'].sudo()
        groups = Quant._read_group([
            ('inventory_quantity_set', '=', True), ('company_id', 'in', companies.ids),
            ('write_date', '<', limit), ('location_id.usage', 'in', ('internal', 'transit'))],
            ['location_id', 'company_id'], ['__count'])
        return [{
            'message': t("%(location)s: %(count)s counted quantities not applied for more than %(days)s days.",
                         location=location.display_name, count=count, days=days),
            'facts': t("%(count)s stock records have a counted quantity that was never applied.", count=count),
            'cause': t("A count changes the stock only when someone presses Apply."),
            'impact': t("The stock and the valuation still show the old quantities, and the counts get older."),
            'action': t("Open Physical Inventory, filter on this location, check and apply the counts."),
            'location_id': location.id, 'company_id': company.id, 'fix': 'open_stock',
        } for location, company, count in groups]

    def _location_count_overdue(self, companies):
        t = self.env._
        Quant = self.env['stock.quant'].sudo()
        groups = Quant._read_group([
            ('inventory_date', '<', fields.Date.context_today(self)), ('company_id', 'in', companies.ids),
            ('location_id.usage', '=', 'internal'), ('quantity', '!=', 0)],
            ['location_id', 'company_id'], ['__count', 'inventory_date:min'])
        return [{
            'message': t("%(location)s: %(count)s products past their scheduled count date.",
                         location=location.display_name, count=count),
            'facts': t("Earliest scheduled count: %(date)s.", date=self._date_text(first)),
            'cause': t("Odoo plans counts from the location's inventory frequency and the yearly inventory date in "
                       "the settings."),
            'impact': t("Differences between the system and the shelf stay unnoticed longer."),
            'action': t("Count these products from Physical Inventory, or change the frequency on the location."),
            'location_id': location.id, 'company_id': company.id, 'fix': 'open_stock',
        } for location, company, count, first in groups]

    # ------------------------------------------------------------------
    # Warehouse and valuation setup
    # ------------------------------------------------------------------
    def _setup_no_lots(self, companies):
        t = self.env._
        res = []
        Product = self.env['product.product'].sudo()
        types = self.env['stock.picking.type'].sudo().search([
            ('company_id', 'in', companies.ids), ('code', 'in', ('incoming', 'outgoing', 'internal')),
            ('use_create_lots', '=', False), ('use_existing_lots', '=', False)])
        for ptype in types:
            tracked = Product.search_count(self._company_domain(ptype.company_id) + [
                ('is_storable', '=', True), ('tracking', '!=', 'none')])
            if not tracked:
                continue
            res.append({
                'message': t("%(type)s does not ask for lot or serial numbers.", type=ptype.display_name),
                'facts': t("Create New and Use Existing are both off. Tracked products in this company: %(count)s.",
                           count=tracked),
                'cause': t("When an operation type neither creates nor uses lots, Odoo does not ask for numbers "
                           "and validates tracked products without them."),
                'impact': t("Tracked products move without a lot, so stock appears without numbers and later "
                            "operations that need them cannot reserve it."),
                'action': t("Tick Create New (receipts) or Use Existing (deliveries, internal) on the operation "
                            "type, unless these products never pass through it."),
                'res_model': 'stock.picking.type', 'res_id': ptype.id, 'record_name': ptype.display_name,
                'company_id': ptype.company_id.id, 'fix': 'open_record',
            })
        return res

    def _setup_manual_reservation(self, companies):
        t = self.env._
        types = self.env['stock.picking.type'].sudo().search([
            ('company_id', 'in', companies.ids), ('code', '=', 'outgoing'), ('reservation_method', '=', 'manual')])
        return [{
            'message': t("%(type)s reserves only when someone presses Check Availability.", type=ptype.display_name),
            'facts': t("Reservation method: Manually."),
            'cause': t("With manual reservation the scheduler does not reserve these transfers, even when stock is "
                       "free."),
            'impact': t("Transfers stay waiting with free stock on the shelf, and the first person to press Check "
                        "Availability gets the stock, whatever the order of the transfers."),
            'action': t("Set the reservation method to At Confirmation or Before scheduled date, unless manual "
                        "reservation is wanted."),
            'res_model': 'stock.picking.type', 'res_id': ptype.id, 'record_name': ptype.display_name,
            'company_id': ptype.company_id.id, 'fix': 'open_record',
        } for ptype in types]

    def _setup_rule_no_source(self, companies):
        t = self.env._
        rules = self.env['stock.rule'].sudo().search(self._company_domain(companies) + [
            ('action', 'in', ('pull', 'pull_push')), ('location_src_id', '=', False), ('route_id.active', '=', True)])
        return [{
            'message': t("Rule %(rule)s takes stock but has no source location.", rule=rule.display_name),
            'facts': t("Route %(route)s, destination %(dest)s, operation type %(type)s.", route=rule.route_id.name,
                       dest=rule.location_dest_id.display_name, type=rule.picking_type_id.display_name or '-'),
            'cause': t("A rule that pulls stock must know where to take it from."),
            'impact': t("Every replenishment that uses this rule fails with \"No source location defined on stock "
                        "rule\"."),
            'action': t("Set the source location on the rule."),
            'res_model': 'stock.rule', 'res_id': rule.id, 'record_name': rule.display_name,
            'company_id': (rule.company_id or self.env.company).id, 'fix': 'open_record',
        } for rule in rules]

    def _setup_location_usage(self, companies):
        """Partner and virtual locations turned into stock locations make stock and value appear from nowhere."""
        t = self.env._
        res = []
        expected = [('stock.stock_location_suppliers', 'supplier'), ('stock.stock_location_customers', 'customer')]
        labels = dict(self.env['stock.location']._fields['usage']._description_selection(self.env))
        wrong = self.env['stock.location']
        for xmlid, usage in expected:
            location = self.env.ref(xmlid, raise_if_not_found=False)
            if location and location.usage != usage:
                wrong |= location
        partners = self.env.ref('stock.stock_location_locations_partner', raise_if_not_found=False)
        if partners:
            wrong |= self.env['stock.location'].sudo().search([
                ('id', 'child_of', partners.id), ('usage', 'in', ('internal', 'transit'))])
        for location in wrong:
            res.append({
                'message': t("%(location)s is typed %(usage)s.", location=location.display_name,
                             usage=labels.get(location.usage, location.usage)),
                'facts': t("Location type: %(usage)s. It sits under %(parent)s.",
                           usage=labels.get(location.usage, location.usage),
                           parent=location.location_id.display_name or '-'),
                'cause': t("Odoo counts stock and value only in internal and transit locations. A vendor or customer "
                           "location typed internal or transit makes every receipt or delivery through it look like "
                           "stock kept in the warehouse."),
                'impact': t("On hand quantities and the inventory value include goods that are really at a partner; "
                            "the valuation can turn negative."),
                'action': t("Set the location type back to Vendor or Customer. Count or move what Odoo shows there "
                            "first."),
                'res_model': 'stock.location', 'res_id': location.id, 'record_name': location.display_name,
                'company_id': (location.company_id or self.env.company).id, 'fix': 'open_record',
            })
        return res

    def _setup_valuation_accounts(self, companies):
        t = self.env._
        res = []
        Quant = self.env['stock.quant'].sudo()
        for company in companies:
            if 'account_stock_valuation_id' not in company._fields:
                continue
            if not Quant.search_count([('company_id', '=', company.id), ('location_id.usage', '=', 'internal'),
                                       ('quantity', '>', 0)], limit=1):
                continue
            missing = []
            if not company.account_stock_valuation_id:
                missing.append(t("stock valuation account"))
            if not company.account_stock_journal_id:
                missing.append(t("stock journal"))
            if not missing:
                continue
            res.append({
                'message': t("%(company)s: the %(missing)s for inventory valuation is not set.",
                             company=company.name, missing=t(' and ').join(missing)),
                'facts': t("The company holds stock. Missing in Accounting settings: %(missing)s.",
                           missing=', '.join(missing)),
                'cause': t("Odoo needs both to post the inventory valuation (the closing entry)."),
                'impact': t("Closing stops with \"Please set the Valuation Account for Inventory Valuation in the "
                            "settings\" or the journal message, so the stock value never reaches the balance sheet."),
                'action': t("Set them in Accounting, Configuration, Settings, Inventory Valuation."),
                'company_id': company.id, 'res_model': 'res.company', 'res_id': company.id,
                'record_name': company.name,
            })
        return res

    # ------------------------------------------------------------------
    # Orders that create stock moves
    # ------------------------------------------------------------------
    def _order_po_no_receipt(self, companies):
        t = self.env._
        if 'purchase.order.line' not in self.env:
            return []
        res = []
        lines = self.env['purchase.order.line'].sudo().search([
            ('order_id.state', '=', 'purchase'), ('company_id', 'in', companies.ids),
            ('product_id.is_storable', '=', True), ('display_type', '=', False)])
        for line in lines:
            uom = line.uom_id
            if uom.compare(line.qty_received, line.product_qty) >= 0:
                continue
            if line.move_ids.filtered(lambda m: m.state not in ('done', 'cancel')):
                continue
            res.append({
                'message': t("%(order)s: %(product)s, %(received)s of %(ordered)s received and no receipt is open.",
                             order=line.order_id.name, product=line.product_id.display_name,
                             received=qty_text(line.qty_received), ordered=self._q(line.product_qty, uom)),
                'facts': t("Receipts of this line: %(list)s.", list=', '.join(
                    '%s (%s)' % (m.reference or '', dict(m._fields['state'].selection).get(m.state))
                    for m in line.move_ids[:8]) or t('none')),
                'cause': t("The receipt for the rest was cancelled or deleted. Odoo creates receipts only when the "
                           "order is confirmed or its quantity changes."),
                'impact': t("The rest can never be received in Odoo, the order stays open, and the forecast no "
                            "longer counts it."),
                'action': t("If the goods still come, change the ordered quantity and save: Odoo creates a receipt "
                            "for what is missing. If they will not come, lower the quantity to what was received."),
                'product_id': line.product_id.id, 'res_model': 'purchase.order', 'res_id': line.order_id.id,
                'record_name': line.order_id.name, 'company_id': line.company_id.id, 'fix': 'open_record',
            })
        return res

    def _order_so_no_delivery(self, companies):
        t = self.env._
        if 'sale.order.line' not in self.env or 'move_ids' not in self.env['sale.order.line']._fields:
            return []
        res = []
        lines = self.env['sale.order.line'].sudo().search([
            ('order_id.state', '=', 'sale'), ('company_id', 'in', companies.ids),
            ('product_id.is_storable', '=', True), ('display_type', '=', False)])
        for line in lines:
            uom = line.product_uom_id
            if uom.compare(line.qty_delivered, line.product_uom_qty) >= 0:
                continue
            if line.move_ids.filtered(lambda m: m.state not in ('done', 'cancel')):
                continue
            res.append({
                'message': t("%(order)s: %(product)s, %(delivered)s of %(ordered)s delivered and no delivery is open.",
                             order=line.order_id.name, product=line.product_id.display_name,
                             delivered=qty_text(line.qty_delivered), ordered=self._q(line.product_uom_qty, uom)),
                'facts': t("Deliveries of this line: %(list)s.", list=', '.join(
                    '%s (%s)' % (m.reference or '', dict(m._fields['state'].selection).get(m.state))
                    for m in line.move_ids[:8]) or t('none')),
                'cause': t("The delivery was cancelled, or Odoo could not create it when the order was confirmed "
                           "(for example no route found for the product)."),
                'impact': t("Nothing will ship the rest unless someone acts, and the customer waits."),
                'action': t("If you still deliver it, change the quantity on the order line and save: Odoo runs the "
                            "routes again and creates the delivery. If not, lower the quantity."),
                'product_id': line.product_id.id, 'res_model': 'sale.order', 'res_id': line.order_id.id,
                'record_name': line.order_id.name, 'company_id': line.company_id.id, 'fix': 'open_record',
            })
        return res

    def _component_findings(self, record, moves, label):
        res = []
        Picking = self.env['stock.picking']
        for move in moves:
            if move.state in ('done', 'cancel') or move._should_bypass_reservation():
                continue
            data = self._availability(move)
            if data['uom'].compare(data['missing'], 0) <= 0:
                continue
            finding = self._availability_finding(Picking, move, data, False)
            finding['message'] = '%s: %s' % (record.name, finding['message'])
            finding['facts'] = '%s\n%s' % (label, finding['facts'])
            if finding.get('fix') not in ('check_availability', 'open_previous'):
                finding['fix'] = 'open_record'
            finding.update(res_model=record._name, res_id=record.id, record_name=record.name,
                           company_id=record.company_id.id)
            res.append(finding)
        return res

    def _order_mo_components(self, companies):
        t = self.env._
        if 'mrp.production' not in self.env:
            return []
        res = []
        limit = self._param('scan_limit', 500)
        productions = self.env['mrp.production'].sudo().search([
            ('state', 'in', ('confirmed', 'progress')), ('reservation_state', '!=', 'assigned'),
            ('company_id', 'in', companies.ids)], order='date_start, id', limit=limit)
        for mo in productions:
            label = t("Component of %(mo)s for %(product)s, starting %(date)s.", mo=mo.name,
                      product=mo.product_id.display_name, date=self._date_text(mo.date_start))
            res += self._component_findings(mo, mo.move_raw_ids, label)
        return res

    def _order_mo_no_bom(self, companies):
        t = self.env._
        if 'mrp.production' not in self.env:
            return []
        productions = self.env['mrp.production'].sudo().search([
            ('state', 'in', ('confirmed', 'progress')), ('bom_id', '=', False), ('move_raw_ids', '=', False),
            ('company_id', 'in', companies.ids)])
        return [{
            'message': t("%(mo)s makes %(product)s without a bill of materials or components.", mo=mo.name,
                         product=mo.product_id.display_name),
            'facts': t("Origin: %(origin)s.", origin=mo.origin or '-'),
            'cause': t("When the Manufacture route runs for a product without a bill of materials, Odoo still "
                       "creates the order, with no components."),
            'impact': t("Producing it adds stock without consuming anything, and its cost is only the operations."),
            'action': t("Create the bill of materials and add the components to this order, or cancel it."),
            'product_id': mo.product_id.id, 'res_model': 'mrp.production', 'res_id': mo.id,
            'record_name': mo.name, 'company_id': mo.company_id.id, 'fix': 'open_record',
        } for mo in productions]

    def _order_repair_parts(self, companies):
        t = self.env._
        if 'repair.order' not in self.env:
            return []
        res = []
        repairs = self.env['repair.order'].sudo().search([
            ('state', '=', 'confirmed'), ('company_id', 'in', companies.ids)])
        for repair in repairs:
            parts = repair.move_ids.filtered(lambda m: m.repair_line_type == 'add')
            label = t("Part for repair %(repair)s of %(product)s.", repair=repair.name,
                      product=repair.product_id.display_name or '-')
            res += self._component_findings(repair, parts, label)
        return res

    def _order_landed_draft(self, companies):
        t = self.env._
        if 'stock.landed.cost' not in self.env:
            return []
        limit = fields.Date.context_today(self) - timedelta(days=1)
        costs = self.env['stock.landed.cost'].sudo().search([
            ('state', '=', 'draft'), ('company_id', 'in', companies.ids), ('date', '<=', limit)])
        res = []
        for cost in costs:
            done = cost.picking_ids.filtered(lambda p: p.state == 'done')
            if not done:
                continue
            res.append({
                'message': t("%(cost)s is still a draft, for receipts already done.", cost=cost.name),
                'facts': t("Dated %(date)s, amount %(amount)s, receipts %(list)s.", date=self._date_text(cost.date),
                           amount=cost.amount_total, list=', '.join(done.mapped('name'))),
                'cause': t("Landed costs change the value of the received goods only when they are validated."),
                'impact': t("These goods are valued without the extra costs, so the valuation and the margins on "
                            "their sales are off."),
                'action': t("Open it, press Compute, check the split and Validate."),
                'res_model': 'stock.landed.cost', 'res_id': cost.id, 'record_name': cost.name,
                'company_id': cost.company_id.id, 'related_picking_ids': done.ids, 'fix': 'open_record',
            })
        return res


class PrismaDoctorProductHealth(models.Model):
    """One line per stored product and company: its status and why, healthy or not."""
    _name = 'prisma.doctor.product.health'
    _description = 'Inventory Doctor product checkup'
    _order = 'status_rank, product_id'
    _rec_name = 'product_id'

    product_id = fields.Many2one('product.product', required=True, ondelete='cascade', index=True, readonly=True)
    product_tmpl_id = fields.Many2one(related='product_id.product_tmpl_id', store=True)
    default_code = fields.Char(related='product_id.default_code')
    categ_id = fields.Many2one(related='product_id.categ_id', store=True)
    company_id = fields.Many2one('res.company', required=True, index=True, readonly=True)
    uom_id = fields.Many2one(related='product_id.uom_id')
    status = fields.Selection([
        ('blocker', 'Blocks work'),
        ('warning', 'Needs attention'),
        ('info', 'Good to know'),
        ('ok', 'Healthy'),
    ], required=True, default='ok', readonly=True, index=True)
    status_rank = fields.Integer(readonly=True)
    summary = fields.Text(readonly=True, help="The worst problem found, or why the product is healthy.")
    on_hand = fields.Float(digits='Product Unit', readonly=True)
    free = fields.Float('Free', digits='Product Unit', readonly=True)
    incoming = fields.Float('Coming in', digits='Product Unit', readonly=True)
    outgoing = fields.Float('Going out', digits='Product Unit', readonly=True)
    forecast = fields.Float(digits='Product Unit', readonly=True)
    finding_count = fields.Integer('Problems', readonly=True)
    checked_on = fields.Datetime('Checked on', readonly=True)
    value = fields.Float('Stock value', digits='Product Price', readonly=True)
    out_qty = fields.Float('Used or sold', digits='Product Unit', readonly=True,
                           help="Delivered or consumed during the period set in the settings.")
    days_since_out = fields.Integer('Days since last use', readonly=True)
    days_of_supply = fields.Integer('Days of supply', readonly=True,
                                    help="How long the stock lasts at the pace of the period. 9999: no use at all.")
    turnover = fields.Float('Turnover', digits=(16, 1), readonly=True, help="Times a year the stock is used up.")
    abc_class = fields.Selection([('a', 'A'), ('b', 'B'), ('c', 'C')], 'ABC', readonly=True,
                                 help="A: products making 80 percent of the value used, B: the next 15 percent, C: the rest.")
    stock_class = fields.Selection([('dead', 'Dead'), ('slow', 'Slow'), ('normal', 'Moving'), ('none', 'No stock')],
                                   'Movement', readonly=True)
    adj_count = fields.Integer('Count corrections', readonly=True)

    _product_company_unique = models.Constraint('unique(product_id, company_id)',
                                                'One checkup line per product and company.')

    def action_open_findings(self):
        self.ensure_one()
        action = self.env['ir.actions.act_window']._for_xml_id('prisma_inventory_doctor.action_doctor_finding')
        action['domain'] = [('product_id', '=', self.product_id.id), ('company_id', '=', self.company_id.id)]
        action['context'] = {'search_default_open': 1}
        return action

    def action_open_product(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_window', 'res_model': 'product.template', 'res_id': self.product_tmpl_id.id,
                'view_mode': 'form', 'views': [(False, 'form')]}

    @api.model
    def _checkup(self, companies, products=None):
        t = self.env._
        Finding = self.env['prisma.doctor.finding'].sudo()
        engine = self.env['prisma.doctor.engine'].with_context(
            prisma_doctor_stats_cache=self.env.context.get('prisma_doctor_stats_cache', {}))
        now = fields.Datetime.now()
        for company in companies:
            stats = engine._product_stats(company)
            domain = [('is_storable', '=', True), '|', ('company_id', '=', False), ('company_id', '=', company.id)]
            if products is not None:
                domain.append(('id', 'in', products.ids))
            company_products = self.env['product.product'].sudo().search(domain)
            existing = {h.product_id.id: h for h in self.sudo().search(
                [('company_id', '=', company.id)] + ([('product_id', 'in', products.ids)] if products is not None
                                                    else []))}
            findings = Finding.search([('state', '=', 'open'), ('company_id', '=', company.id),
                                       ('product_id', 'in', company_products.ids)])
            # Lead with the root cause: the worst severity first, then product level findings (why it is not
            # replenished) before the orders and transfers that suffer from it.
            area_order = {'product': 0, 'order': 1, 'lot': 2, 'stock': 3, 'location': 4, 'setup': 5, 'transfer': 6}
            findings = findings.sorted(lambda f: (f.severity_rank, area_order.get(f.scope, 9),
                                                  f.check_id.sequence, f.id))
            by_product = {}
            for finding in findings:
                by_product.setdefault(finding.product_id.id, []).append(finding)
            rules = {}
            for op in self.env['stock.warehouse.orderpoint'].sudo().search([('company_id', '=', company.id), ('product_id', 'in', company_products.ids)]):
                rules.setdefault(op.product_id.id, []).append(op)
            to_create = []
            for start in range(0, len(company_products), 400):
                batch = company_products[start:start + 400].with_context(allowed_company_ids=[company.id])
                for product in batch:
                    uom = product.uom_id
                    found = by_product.get(product.id, [])
                    on_hand, forecast = product.qty_available, product.virtual_available
                    incoming, outgoing, free = product.incoming_qty, product.outgoing_qty, product.free_qty
                    if found:
                        status = found[0].severity
                        summary = found[0].message
                        if len(found) > 1:
                            summary += ' ' + t("(%s more problems)", len(found) - 1)
                    else:
                        status = 'ok'
                        if uom.is_zero(on_hand) and uom.is_zero(incoming) and uom.is_zero(outgoing):
                            summary = t("Healthy: no stock and no open demand.")
                        else:
                            summary = t("Healthy: on hand %(on_hand)s, forecast %(forecast)s after open receipts "
                                        "and deliveries; every confirmed demand is covered.",
                                        on_hand=qty_text(on_hand), forecast=qty_text(forecast))
                        ops = rules.get(product.id, [])
                        if ops:
                            summary += ' ' + t("Reordering rules: %(list)s.", list=', '.join(
                                '%s min %s max %s' % (op.warehouse_id.name, qty_text(op.product_min_qty),
                                                      qty_text(op.product_max_qty)) for op in ops[:3]))
                    r = stats.get(product.id)
                    if r:
                        vals_stats = {
                            'value': r['value'], 'out_qty': r['out_qty'],
                            'days_since_out': r['days_since_out'] if r['days_since_out'] is not False else 0,
                            'days_of_supply': int(min(r['days_of_supply'], 9999)), 'turnover': r['turnover'],
                            'abc_class': r.get('abc') or False, 'stock_class': engine._stock_class(product, r),
                            'adj_count': r['adj_nonzero'],
                        }
                    else:
                        vals_stats = {'value': 0.0, 'out_qty': 0.0, 'days_since_out': 0, 'days_of_supply': 0,
                                      'turnover': 0.0, 'abc_class': False, 'stock_class': 'none', 'adj_count': 0}
                    vals = {'status': status, 'status_rank': RANK[status], 'summary': summary, **vals_stats,
                            'on_hand': on_hand, 'free': free, 'incoming': incoming, 'outgoing': outgoing,
                            'forecast': forecast, 'finding_count': len(found), 'checked_on': now}
                    line = existing.pop(product.id, None)
                    if line:
                        line.write(vals)
                    else:
                        to_create.append(dict(vals, product_id=product.id, company_id=company.id))
            self.sudo().create(to_create)
            for gone in existing.values():
                gone.unlink()
        return True


class ProductTemplate(models.Model):
    _inherit = 'product.template'

    doctor_health_status = fields.Selection([
        ('blocker', 'Blocks work'),
        ('warning', 'Needs attention'),
        ('info', 'Good to know'),
        ('ok', 'Healthy'),
    ], string='Doctor', compute='_compute_doctor_health')
    doctor_health_summary = fields.Text(compute='_compute_doctor_health')

    @api.depends_context('company', 'allowed_company_ids')
    def _compute_doctor_health(self):
        Health = self.env['prisma.doctor.product.health'].sudo()
        lines = Health.search([('product_tmpl_id', 'in', self.ids), ('company_id', 'in', self.env.companies.ids)])
        for template in self:
            mine = lines.filtered(lambda h, t=template: h.product_tmpl_id == t).sorted('status_rank')
            template.doctor_health_status = mine[:1].status or False
            template.doctor_health_summary = mine[:1].summary or False

    def action_doctor_health(self):
        self.ensure_one()
        return self.env['prisma.doctor.examine'].open_product(self.product_variant_ids[:1], self.env.company)
