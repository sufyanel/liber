import logging

from datetime import timedelta

from odoo import _, api, fields, models
from odoo.exceptions import UserError
from odoo.tools import SQL

from .doctor_engine import qty_text

_logger = logging.getLogger(__name__)

BYPASS_USAGES = ('supplier', 'customer', 'inventory', 'production')


class PrismaDoctorEngine(models.AbstractModel):
    _inherit = 'prisma.doctor.engine'

    # ------------------------------------------------------------------
    # Stock on hand scan
    # ------------------------------------------------------------------
    @api.model
    def scan_stock(self, companies=None):
        companies = companies or self.env.companies
        checks = self._active_checks('stock')
        results = []
        for code in checks:
            method = getattr(self, '_stock_%s' % code, None)
            if not method:
                continue
            try:
                found = method(companies) or []
            except Exception:
                _logger.exception("Inventory Doctor stock check %s failed", code)
                continue
            for res in found:
                res['code'] = code
            results += found
        self._store_stock_findings(results, checks, companies)
        return len(results)

    def _store_stock_findings(self, results, checks, companies):
        Finding = self.env['prisma.doctor.finding'].sudo()
        now = fields.Datetime.now()
        previous = Finding.search([('scope', '=', 'stock'), ('state', 'in', ('open', 'ignored')),
                                   ('company_id', 'in', companies.ids)])

        def key(check_id, product_id, location_id, lot_id):
            return (check_id, product_id or False, location_id or False, lot_id or False)

        ignored = {key(f.check_id.id, f.product_id.id, f.location_id.id, f.lot_id.id) for f in previous if f.state == 'ignored'}
        open_by_key = {key(f.check_id.id, f.product_id.id, f.location_id.id, f.lot_id.id): f
                       for f in previous if f.state == 'open'}
        to_create = []
        reasons = self._stock_reasons()
        for res in results:
            check = checks[res['code']]
            k = key(check.id, res.get('product_id'), res.get('location_id'), res.get('lot_id'))
            if k in ignored:
                continue
            fix = self._pick_cure(res['code'], res)
            vals = {
                'check_id': check.id,
                'severity': check.severity,
                'message': res['message'],
                'facts': res.get('facts') or False,
                'cause': res.get('cause') or reasons.get(res['code'], (False,) * 3)[0],
                'impact': res.get('impact') or reasons.get(res['code'], (False,) * 3)[1],
                'action_text': res.get('action') or reasons.get(res['code'], (False,) * 3)[2],
                'product_id': res.get('product_id'),
                'location_id': res.get('location_id'),
                'lot_id': res.get('lot_id'),
                'quant_id': res.get('quant_id'),
                'fix_id': fix.id if fix else False,
                'quantity': res.get('quantity') or 0.0, 'value': res.get('value') or 0.0,
                'cure_value': res.get('cure_value') or 0.0,
                'company_id': res.get('company_id') or self.env.company.id,
            }
            existing = open_by_key.pop(k, None)
            if existing:
                existing.write({k: vals[k] for k in ('message', 'facts', 'cause', 'impact', 'action_text',
                                                     'severity', 'fix_id', 'quant_id', 'quantity', 'value',
                                                     'cure_value')})
            else:
                to_create.append(vals)
        for gone in open_by_key.values():
            gone.write({'state': 'solved', 'solved_on': now})
        Finding.create(to_create)

    def _stock_reasons(self):
        t = self.env._
        return {
            'reservation_mismatch': (
                t("Odoo keeps the reserved quantity twice: on the stock record and on the open transfer lines. They "
                  "should always match; here they do not, usually after stock was changed outside a transfer or "
                  "a transfer was edited while reserved."),
                t("Transfers of this product here can stop with \"It is not possible to unreserve more products "
                  "than you have in stock\"."),
                t("Use Reservation repair (the Fix): it sets the stock record to what the transfers really reserve."),
            ),
            'reservation_on_closed': (
                t("A done or cancelled transfer should hold nothing, but open lines were left on it."),
                t("The stock they hold looks reserved, so other transfers cannot use it."),
                t("Use Reservation repair (the Fix) to release it."),
            ),
            'negative_quant': (
                t("Odoo lets stock go below zero when more is sent out of a location than it knows is there."),
                t("Reports and the forecast count fewer goods than you have; reservations from here are refused."),
                t("Count the location and apply the inventory adjustment, then look at the transfers listed."),
            ),
            'quant_in_view': (
                t("View locations only group other locations and must never hold stock."),
                t("Transfers from this location fail, and this stock is never reserved."),
                t("Move the quantity into a real sub location with an inventory adjustment."),
            ),
            'tracked_without_lot': (
                t("The product is tracked, but this stock has no lot or serial number, usually because tracking "
                  "was turned on after the stock was there."),
                t("Operations that ask for lots cannot reserve this stock."),
                t("Set the numbers with an inventory adjustment."),
            ),
            'serial_multiple': (
                t("A serial number is one unit in one place."),
                t("Moving it can fail or pick the wrong unit."),
                t("Count the units and correct the stock."),
            ),
            'quant_company': (
                t("Stock must belong to the company of its location."),
                t("Transfers between the two companies fail with a company error."),
                t("Correct the stock with an inventory adjustment in the right company."),
            ),
        }

    def _last_moves_out(self, product, location, lot=None, limit=3):
        """The last done moves out of a location, to show how stock went negative."""
        domain = [('product_id', '=', product.id), ('location_id', '=', location.id), ('state', '=', 'done')]
        if lot:
            domain.append(('lot_id', '=', lot.id))
        lines = self.env['stock.move.line'].sudo().search(domain, order='date desc, id desc', limit=limit)
        return ', '.join('%s %s (%s)' % (l.reference or l.picking_id.name or '', qty_text(l.quantity_product_uom),
                                        fields.Date.to_string(l.date.date())) for l in lines)

    def _location_filter(self, companies, alias='l'):
        return SQL("%s.usage NOT IN %s AND (%s.company_id IS NULL OR %s.company_id IN %s)",
                   SQL.identifier(alias), BYPASS_USAGES, SQL.identifier(alias), SQL.identifier(alias),
                   tuple(companies.ids))

    def _reservation_differences(self, companies, product_ids=None):
        product_filter = SQL("AND sml.product_id IN %s", tuple(product_ids)) if product_ids else SQL("")
        quant_filter = SQL("AND q.product_id IN %s", tuple(product_ids)) if product_ids else SQL("")
        query = SQL("""
            WITH ml AS (
                SELECT sml.product_id, sml.location_id, sml.lot_id, sml.package_id, sml.owner_id,
                       SUM(sml.quantity_product_uom) AS qty
                  FROM stock_move_line sml
                  JOIN stock_location l ON l.id = sml.location_id
                  JOIN product_product pp ON pp.id = sml.product_id
                  JOIN product_template pt ON pt.id = pp.product_tmpl_id
                 WHERE sml.state NOT IN ('done', 'cancel') AND pt.is_storable AND %(loc)s %(pf)s
              GROUP BY 1, 2, 3, 4, 5
            ), q AS (
                SELECT q.product_id, q.location_id, q.lot_id, q.package_id, q.owner_id,
                       SUM(q.reserved_quantity) AS qty, SUM(q.quantity) AS on_hand,
                       MIN(q.id) AS quant_id, MIN(q.company_id) AS company_id
                  FROM stock_quant q
                  JOIN stock_location l ON l.id = q.location_id
                 WHERE %(loc)s %(qf)s
              GROUP BY 1, 2, 3, 4, 5
            )
            SELECT COALESCE(q.product_id, ml.product_id), COALESCE(q.location_id, ml.location_id),
                   COALESCE(q.lot_id, ml.lot_id), COALESCE(q.qty, 0), COALESCE(ml.qty, 0), q.quant_id, q.company_id,
                   COALESCE(q.on_hand, 0)
              FROM q
         FULL JOIN ml ON ml.product_id = q.product_id AND ml.location_id = q.location_id
                     AND ml.lot_id IS NOT DISTINCT FROM q.lot_id
                     AND ml.package_id IS NOT DISTINCT FROM q.package_id
                     AND ml.owner_id IS NOT DISTINCT FROM q.owner_id
             WHERE ABS(COALESCE(q.qty, 0) - COALESCE(ml.qty, 0)) > 0.00001
                OR (COALESCE(q.on_hand, 0) >= 0 AND COALESCE(q.qty, 0) - COALESCE(q.on_hand, 0) > 0.00001)
        """, loc=self._location_filter(companies), pf=product_filter, qf=quant_filter)
        self.env.flush_all()
        self.env.cr.execute(query)
        return self.env.cr.fetchall()

    def _stock_reservation_mismatch(self, companies):
        res = []
        Product = self.env['product.product'].sudo()
        Location = self.env['stock.location'].sudo()
        for product_id, location_id, lot_id, quant_reserved, line_reserved, quant_id, company_id, on_hand in \
                self._reservation_differences(companies):
            product = Product.browse(product_id)
            location = Location.browse(location_id)
            uom = product.uom_id
            if uom.compare(quant_reserved, line_reserved) != 0:
                message = _("%(product)s in %(location)s: the stock record reserves %(quant)s %(uom)s, the open "
                            "transfer lines reserve %(lines)s.",
                            product=product.display_name, location=location.display_name,
                            quant=qty_text(quant_reserved), lines=qty_text(line_reserved), uom=uom.name)
                cause = False
            else:
                message = _("%(product)s in %(location)s: %(reserved)s %(uom)s reserved, only %(on_hand)s on hand.",
                            product=product.display_name, location=location.display_name,
                            reserved=qty_text(quant_reserved), on_hand=qty_text(on_hand), uom=uom.name)
                cause = _("Stock left this location without going through a transfer (for example an inventory "
                          "adjustment), so some transfers count on goods that are not there.")
            holders = self.env['stock.move.line'].sudo().search([
                ('product_id', '=', product_id), ('location_id', '=', location_id), ('lot_id', '=', lot_id),
                ('state', 'not in', ('done', 'cancel')), ('quantity', '>', 0)], limit=8)
            facts = _("On hand %(on_hand)s, reserved on the stock record %(quant)s, reserved by open lines "
                      "%(lines)s.", on_hand=qty_text(on_hand), quant=qty_text(quant_reserved),
                      lines=qty_text(line_reserved))
            if holders:
                facts += '\n' + _("Open lines: %(list)s.", list=', '.join(
                    '%s (%s)' % (h.reference or h.picking_id.name or '', qty_text(h.quantity_product_uom))
                    for h in holders))
            res.append({
                'message': message,
                **({'cause': cause} if cause else {}),
                'facts': facts,
                'product_id': product_id, 'location_id': location_id, 'lot_id': lot_id, 'quant_id': quant_id,
                'company_id': company_id or location.company_id.id, 'fix': 'repair_reservation',
            })
        return res

    def _stock_reservation_on_closed(self, companies):
        lines = self.env['stock.move.line'].sudo().search([
            ('state', 'not in', ('done', 'cancel')),
            ('quantity', '>', 0),
            ('picking_id.state', 'in', ('done', 'cancel')),
            ('company_id', 'in', companies.ids),
        ])
        res = []
        for picking, group in lines.grouped('picking_id').items():
            res.append({
                'message': _("%(picking)s is %(state)s but still has %(count)s open line(s) holding stock: %(products)s. "
                             "That stock cannot be used by other transfers. Reservation repair releases it.",
                             picking=picking.name, state=dict(picking._fields['state']._description_selection(self.env))[picking.state],
                             count=len(group), products=', '.join(group.product_id[:5].mapped('display_name'))),
                'product_id': group[0].product_id.id, 'location_id': group[0].location_id.id,
                'company_id': picking.company_id.id, 'fix': 'repair_reservation',
            })
        return res

    def _quant_domain(self, companies):
        return [('location_id.usage', 'in', ('internal', 'transit')), ('company_id', 'in', companies.ids)]

    def _stock_negative_quant(self, companies):
        quants = self.env['stock.quant'].sudo().search(self._quant_domain(companies) + [('quantity', '<', 0)])
        return [{
            'message': _("%(product)s shows %(qty)s %(uom)s in %(location)s%(lot)s. Negative stock means goods were "
                         "sent out before they were received or counted. Count the location and adjust it.",
                         product=q.product_id.display_name, qty=qty_text(q.quantity),
                         uom=q.product_id.uom_id.name, location=q.location_id.display_name,
                         lot=(_(" (lot %s)", q.lot_id.name) if q.lot_id else '')),
            'facts': (_("Last moves out of %(location)s: %(moves)s.", location=q.location_id.display_name,
                        moves=self._last_moves_out(q.product_id, q.location_id, q.lot_id))
                      if self._last_moves_out(q.product_id, q.location_id, q.lot_id) else False),
            'product_id': q.product_id.id, 'location_id': q.location_id.id, 'lot_id': q.lot_id.id,
            'quant_id': q.id, 'company_id': q.company_id.id, 'fix': 'open_stock',
        } for q in quants]

    def _stock_quant_in_view(self, companies):
        quants = self.env['stock.quant'].sudo().search([
            ('location_id.usage', '=', 'view'), ('quantity', '!=', 0), ('company_id', 'in', companies.ids)])
        return [{
            'message': _("%(product)s has %(qty)s %(uom)s recorded on the view location %(location)s. View locations "
                         "cannot hold stock, so transfers from there fail. Move the quantity into a real sub "
                         "location with an inventory adjustment.",
                         product=q.product_id.display_name, qty=qty_text(q.quantity), uom=q.product_id.uom_id.name,
                         location=q.location_id.display_name),
            'product_id': q.product_id.id, 'location_id': q.location_id.id, 'quant_id': q.id,
            'company_id': q.company_id.id, 'fix': 'open_stock',
        } for q in quants]

    def _stock_tracked_without_lot(self, companies):
        quants = self.env['stock.quant'].sudo().search(self._quant_domain(companies) + [
            ('product_id.tracking', 'in', ('lot', 'serial')), ('lot_id', '=', False), ('quantity', '!=', 0)])
        res = []
        for (product, location), group in quants.grouped(lambda q: (q.product_id, q.location_id)).items():
            res.append({
                'message': _("%(product)s is tracked by lot or serial number, but %(qty)s %(uom)s in %(location)s have "
                             "no number. They cannot be picked for tracked operations until a number is set with an "
                             "inventory adjustment.",
                             product=product.display_name, qty=sum(group.mapped('quantity')),
                             uom=product.uom_id.name, location=location.display_name),
                'product_id': product.id, 'location_id': location.id, 'quant_id': group[0].id,
                'company_id': group[0].company_id.id, 'fix': 'open_stock',
            })
        return res

    def _stock_serial_multiple(self, companies):
        groups = self.env['stock.quant'].sudo()._read_group(
            self._quant_domain(companies) + [('product_id.tracking', '=', 'serial'), ('lot_id', '!=', False),
                                             ('quantity', '>', 0)],
            ['lot_id'], ['quantity:sum', 'location_id:count_distinct'])
        res = []
        for lot, qty, locations in groups:
            if qty > 1.00001 or locations > 1:
                res.append({
                    'message': _("Serial number %(serial)s of %(product)s shows %(qty)s units in %(count)s location(s). "
                                 "A serial number is one unit in one place. Count the units and correct the stock.",
                                 serial=lot.name, product=lot.product_id.display_name, qty=qty, count=locations),
                    'product_id': lot.product_id.id, 'lot_id': lot.id, 'company_id': lot.company_id.id or False,
                    'fix': 'open_stock',
                })
        return res

    def _stock_quant_company(self, companies):
        quants = self.env['stock.quant'].sudo().search(self._quant_domain(companies) + [('quantity', '!=', 0)])
        wrong = quants.filtered(lambda q: q.location_id.company_id and q.company_id != q.location_id.company_id)
        return [{
            'message': _("%(product)s in %(location)s is recorded for %(company)s, but the location belongs to "
                         "%(owner)s. Transfers between the two will fail with a company error.",
                         product=q.product_id.display_name, location=q.location_id.display_name,
                         company=q.company_id.name, owner=q.location_id.company_id.name),
            'product_id': q.product_id.id, 'location_id': q.location_id.id, 'quant_id': q.id,
            'company_id': q.location_id.company_id.id, 'fix': 'open_stock',
        } for q in wrong]

    # ------------------------------------------------------------------
    # Stock fixes
    # ------------------------------------------------------------------
    def _fix_open_stock(self, finding):
        domain = []
        if finding.product_id:
            domain.append(('product_id', '=', finding.product_id.id))
        if finding.location_id:
            domain.append(('location_id', '=', finding.location_id.id))
        if finding.lot_id:
            domain.append(('lot_id', '=', finding.lot_id.id))
        action = self.env['stock.quant'].action_view_inventory()
        action['domain'] = domain
        return action

    def _fix_repair_reservation(self, finding):
        """Make reservations agree with reality, using Odoo's own cleaning first.

        1. Odoo's ``_clean_reservations`` sets every stored reservation to what open
           transfer lines reserve (the same task Odoo runs from its scheduler).
        2. Transfers that are done or cancelled but still hold stock release it.
        3. Where more is reserved than is on hand, the newest unpicked transfers
           release their reservation and are reserved again from what is left.
        """
        product = finding.product_id
        if not product:
            raise UserError(_("This finding is not linked to a product."))
        Quant = self.env['stock.quant'].sudo()
        Quant._clean_reservations()
        stuck = self.env['stock.move'].sudo().search([
            ('product_id', '=', product.id), ('state', 'not in', ('done', 'cancel')),
            ('picking_id.state', 'in', ('done', 'cancel')), ('quantity', '>', 0)])
        if stuck:
            stuck._do_unreserve()
        to_reserve = self.env['stock.move'].sudo()
        over = Quant.search([('product_id', '=', product.id), ('location_id.usage', 'in', ('internal', 'transit')),
                             ('quantity', '>=', 0)]).filtered(
            lambda q: product.uom_id.compare(q.reserved_quantity, q.quantity) > 0)
        for quant in over:
            lines = self.env['stock.move.line'].sudo().search([
                ('product_id', '=', product.id), ('location_id', '=', quant.location_id.id),
                ('lot_id', '=', quant.lot_id.id), ('package_id', '=', quant.package_id.id),
                ('owner_id', '=', quant.owner_id.id), ('state', 'not in', ('done', 'cancel')),
                ('picked', '=', False), ('quantity_product_uom', '>', 0)], order='date desc, id desc')
            for line in lines:
                if product.uom_id.compare(quant.reserved_quantity, quant.quantity) <= 0:
                    break
                move = line.move_id
                move._do_unreserve()
                to_reserve |= move
        if to_reserve:
            to_reserve._action_assign()
        finding.write({'state': 'solved', 'solved_on': fields.Datetime.now(), 'solved_by_id': self.env.uid})
        related = self.env['prisma.doctor.finding'].sudo().search([
            ('scope', '=', 'stock'), ('state', '=', 'open'), ('product_id', '=', product.id),
            ('check_id.code', 'in', ('reservation_mismatch', 'reservation_on_closed'))])
        related.write({'state': 'solved', 'solved_on': fields.Datetime.now(), 'solved_by_id': self.env.uid})


class PrismaDoctorEngineQuantities(models.AbstractModel):
    """Quantities that do not add up: quants against the move history, duplicates, residues."""
    _inherit = 'prisma.doctor.engine'

    def _stock_quant_vs_moves(self, companies):
        """What the stock records say against what the done moves add up to, per product, location and lot."""
        t = self.env._
        cr = self.env.cr
        self.env.flush_all()
        cr.execute("""
            WITH moves AS (
                SELECT ml.product_id, ml.location_dest_id AS location_id, ml.lot_id, ml.quantity_product_uom AS qty
                  FROM stock_move_line ml
                 WHERE ml.state = 'done'
                UNION ALL
                SELECT ml.product_id, ml.location_id, ml.lot_id, -ml.quantity_product_uom
                  FROM stock_move_line ml
                 WHERE ml.state = 'done'
            ), by_moves AS (
                SELECT product_id, location_id, lot_id, SUM(qty) AS qty FROM moves GROUP BY 1, 2, 3
            ), by_quants AS (
                SELECT product_id, location_id, lot_id, SUM(quantity) AS qty FROM stock_quant GROUP BY 1, 2, 3
            )
            SELECT COALESCE(m.product_id, q.product_id), COALESCE(m.location_id, q.location_id),
                   COALESCE(m.lot_id, q.lot_id), COALESCE(m.qty, 0), COALESCE(q.qty, 0)
              FROM by_moves m
              FULL JOIN by_quants q
                ON q.product_id = m.product_id AND q.location_id = m.location_id
               AND q.lot_id IS NOT DISTINCT FROM m.lot_id
              JOIN stock_location loc ON loc.id = COALESCE(m.location_id, q.location_id)
              JOIN product_product pp ON pp.id = COALESCE(m.product_id, q.product_id)
              JOIN product_template pt ON pt.id = pp.product_tmpl_id
             WHERE loc.usage IN ('internal', 'transit') AND loc.company_id IN %s AND pt.is_storable
               AND ABS(COALESCE(m.qty, 0) - COALESCE(q.qty, 0)) > 0.000001
             LIMIT 500
        """, (tuple(companies.ids),))
        rows = cr.fetchall()
        res = []
        Product, Location, Lot = self.env['product.product'], self.env['stock.location'], self.env['stock.lot']
        for product_id, location_id, lot_id, by_moves, by_quants in rows:
            product, location = Product.browse(product_id), Location.browse(location_id)
            uom = product.uom_id
            if uom.compare(by_moves, by_quants) == 0:
                continue
            lot = Lot.browse(lot_id) if lot_id else Lot
            res.append({
                'message': t("%(product)s in %(location)s%(lot)s: stock says %(quants)s, the done moves add up to "
                             "%(moves)s.", product=product.display_name, location=location.display_name,
                             lot=(' (%s)' % lot.name) if lot else '', quants=qty_text(by_quants), moves=qty_text(by_moves)),
                'facts': t("Stock records: %(quants)s %(uom)s. All done moves into this location minus all done moves out "
                           "of it: %(moves)s %(uom)s. Difference: %(diff)s %(uom)s.", quants=qty_text(by_quants),
                           moves=qty_text(by_moves), diff=qty_text(by_quants - by_moves), uom=uom.name),
                'cause': t("Every change to stock should come from a move. A difference means stock was changed outside "
                           "Odoo's moves: an import or a script that wrote the quantity directly, a module that edits "
                           "stock records, or a move deleted after it was done."),
                'impact': t("Reports built on moves (stock at a date, moves analysis, valuation history) and reports built "
                            "on stock records (on hand, availability) show different quantities for this product."),
                'action': t("Count the location and apply the count: Odoo then creates a move for the difference, so both "
                            "agree from that day on. Find what changed the stock outside moves before it happens again."),
                'product_id': product.id, 'location_id': location.id, 'lot_id': lot_id or False,
                'company_id': location.company_id.id, 'fix': 'open_stock',
            })
        return res

    def _stock_duplicate_quants(self, companies):
        t = self.env._
        Quant = self.env['stock.quant'].sudo()
        groups = Quant._read_group(
            [('company_id', 'in', companies.ids)],
            ['product_id', 'location_id', 'lot_id', 'package_id', 'owner_id', 'company_id'],
            ['__count', 'quantity:sum'], having=[('__count', '>', 1)])
        res = []
        for product, location, lot, package, owner, company, count, quantity in groups:
            res.append({
                'message': t("%(product)s in %(location)s is split over %(count)s stock records.",
                             product=product.display_name, location=location.display_name, count=count),
                'facts': t("Same product, location, lot (%(lot)s), package (%(package)s) and owner (%(owner)s); "
                           "together %(qty)s.", lot=lot.name or '-', package=package.name or '-',
                           owner=owner.name or '-', qty=qty_text(quantity)),
                'cause': t("When two operations update the same stock at the same moment, Odoo creates a second record "
                           "rather than fail. Its scheduled task merges them; until then, or when that task does not "
                           "run, the records stay split."),
                'impact': t("Reservations and counts may use one record and not the other, which shows as wrong "
                            "availability or a count that does not match."),
                'action': t("Use Reservation repair: it runs Odoo's own merge first."),
                'product_id': product.id, 'location_id': location.id, 'lot_id': lot.id,
                'company_id': company.id, 'fix': 'repair_reservation',
            })
        return res

    def _stock_quant_residue(self, companies):
        t = self.env._
        digits = self.env['decimal.precision'].precision_get('Product Unit')
        limit = 0.5 * 10 ** -digits
        self.env.flush_all()
        self.env.cr.execute("""
            SELECT q.id FROM stock_quant q JOIN stock_location l ON l.id = q.location_id
             WHERE q.company_id IN %s AND l.usage = 'internal'
               AND ((q.quantity <> 0 AND ABS(q.quantity) < %s) OR (q.quantity = 0 AND q.reserved_quantity <> 0))
             LIMIT 500""", (tuple(companies.ids), limit))
        quants = self.env['stock.quant'].sudo().browse([r[0] for r in self.env.cr.fetchall()])
        return [{
            'message': t("%(product)s in %(location)s: a stock record of %(qty)s, reserved %(reserved)s.",
                         product=q.product_id.display_name, location=q.location_id.display_name,
                         qty=repr(q.quantity), reserved=repr(q.reserved_quantity)),
            'facts': t("Quantity stored: %(qty)r, reserved: %(reserved)r. The unit precision is %(digits)s decimals.",
                       qty=q.quantity, reserved=q.reserved_quantity, digits=digits),
            'cause': t("Rounding left a tiny quantity, or a reservation stayed on a record whose stock is gone."),
            'impact': t("The product shows as in stock or reserved where nothing is, and transfers may try to reserve "
                        "this dust."),
            'action': t("Use Reservation repair: Odoo's cleaning removes empty records and frees the reservation."),
            'product_id': q.product_id.id, 'location_id': q.location_id.id, 'lot_id': q.lot_id.id,
            'quant_id': q.id, 'company_id': q.company_id.id, 'fix': 'repair_reservation',
        } for q in quants]

    def _stock_package_elsewhere(self, companies):
        t = self.env._
        quants = self.env['stock.quant'].sudo().search([
            ('company_id', 'in', companies.ids), ('package_id', '!=', False), ('quantity', '!=', 0)])
        res = []
        for q in quants.filtered(lambda q: q.package_id.location_id and q.package_id.location_id != q.location_id):
            res.append({
                'message': t("Package %(package)s: its content %(product)s is in %(location)s, the package in "
                             "%(pack_location)s.", package=q.package_id.name, product=q.product_id.display_name,
                             location=q.location_id.display_name, pack_location=q.package_id.location_id.display_name),
                'facts': t("%(qty)s of %(product)s in the package.", qty=qty_text(q.quantity),
                           product=q.product_id.display_name),
                'cause': t("A package and its content should always be in the same place. They split when a line moved "
                           "the content without the package, or the package was edited by hand."),
                'impact': t("Moving or picking the whole package takes it from the wrong location, and Odoo may refuse "
                            "to validate (\"You cannot move the same package content more than once\")."),
                'action': t("Move the package to where its content is with an internal transfer, or unpack it."),
                'product_id': q.product_id.id, 'location_id': q.location_id.id, 'quant_id': q.id,
                'company_id': q.company_id.id, 'fix': 'open_stock',
            })
        return res

    def _stock_archived_location(self, companies):
        t = self.env._
        Quant = self.env['stock.quant'].sudo().with_context(active_test=False)
        groups = Quant._read_group([
            ('location_id.active', '=', False), ('location_id.usage', '=', 'internal'),
            ('company_id', 'in', companies.ids), ('quantity', '!=', 0)],
            ['location_id', 'company_id'], ['__count', 'quantity:sum'])
        return [{
            'message': t("%(location)s is archived but still holds %(count)s stock records.",
                         location=location.display_name, count=count),
            'facts': t("%(count)s stock records, %(qty)s units in total.", count=count, qty=qty_text(quantity)),
            'cause': t("Archiving a location hides it; it does not move its stock."),
            'impact': t("The stock disappears from stock reports but is still valued, a known cause of an inventory "
                        "value that does not match the balance sheet."),
            'action': t("Unarchive the location, move or count its stock to zero, then archive it again."),
            'location_id': location.id, 'company_id': company.id,
        } for location, company, count, quantity in groups]

    def _stock_lot_untracked(self, companies):
        t = self.env._
        Quant = self.env['stock.quant'].sudo()
        groups = Quant._read_group([
            ('lot_id', '!=', False), ('product_id.tracking', '=', 'none'), ('company_id', 'in', companies.ids),
            ('location_id.usage', '=', 'internal'), ('quantity', '!=', 0)],
            ['product_id', 'company_id'], ['__count', 'quantity:sum'])
        return [{
            'message': t("%(product)s is not tracked, yet %(count)s of its stock records carry a lot.",
                         product=product.display_name, count=count),
            'facts': t("%(qty)s units recorded with a lot number.", qty=qty_text(quantity)),
            'cause': t("Tracking was switched off after lots were recorded, or stock was imported with lot numbers."),
            'impact': t("Transfers of the product do not ask for lots, but these records still have one, so reservation "
                        "and counts split the stock between records with and without a lot."),
            'action': t("Switch tracking back on if lots matter; otherwise count the stock so it is recorded without lots."),
            'product_id': product.id, 'company_id': company.id,
        } for product, company, count, quantity in groups]

    def _stock_consumable_stock(self, companies):
        t = self.env._
        Quant = self.env['stock.quant'].sudo()
        groups = Quant._read_group([
            ('product_id.is_storable', '=', False), ('company_id', 'in', companies.ids),
            ('location_id.usage', '=', 'internal'), ('quantity', '!=', 0)],
            ['product_id', 'company_id'], ['quantity:sum'])
        return [{
            'message': t("%(product)s does not track inventory but has %(qty)s in stock records.",
                         product=product.display_name, qty=qty_text(quantity)),
            'facts': t("Track Inventory is off on the product; internal stock records add up to %(qty)s.",
                       qty=qty_text(quantity)),
            'cause': t("Track Inventory was switched off while stock existed, so the old records stayed."),
            'impact': t("Odoo ignores these quantities for availability but some reports and the valuation still see "
                        "them."),
            'action': t("Switch Track Inventory on and count the stock to zero, or leave tracking on if the stock is "
                        "real."),
            'product_id': product.id, 'company_id': company.id,
        } for product, company, quantity in groups]

    def _stock_transit_stuck(self, companies):
        """Stock left in a transit location: sent by one warehouse, never received by the other."""
        t = self.env._
        days = self._param('critical_days', 7)
        limit = fields.Datetime.now() - timedelta(days=days)
        quants = self.env['stock.quant'].sudo().search([
            ('location_id.usage', '=', 'transit'), ('quantity', '>', 0), ('company_id', 'in', companies.ids),
            ('in_date', '<=', limit)])
        res = []
        for quant in quants:
            uom = quant.product_id.uom_id
            waiting = self.env['stock.move'].sudo().search([
                ('product_id', '=', quant.product_id.id), ('location_id', '=', quant.location_id.id),
                ('state', 'not in', ('done', 'cancel'))], limit=5)
            res.append({
                'message': t("%(product)s: %(qty)s in %(location)s since %(date)s.",
                             product=quant.product_id.display_name, qty=self._q(quant.quantity, uom),
                             location=quant.location_id.display_name, date=self._date_text(quant.in_date)),
                'facts': (t("Open transfers out of transit: %s.", ', '.join(waiting.mapped('reference')))
                          if waiting else t("No open transfer takes it out of transit.")),
                'cause': t("Goods sent between warehouses or companies go into a transit location until the "
                           "receiving side validates its receipt. This stock was sent more than %s days ago and "
                           "never received.", days),
                'impact': t("Neither warehouse can sell or use it, and it is still valued."),
                'action': (t("Validate the receipt %s if the goods arrived.", waiting[:1].reference) if waiting else
                           t("Receive it with a transfer out of transit, or count the transit location.")),
                'product_id': quant.product_id.id, 'location_id': quant.location_id.id, 'lot_id': quant.lot_id.id,
                'quant_id': quant.id, 'company_id': quant.company_id.id, 'quantity': quant.quantity,
            })
        return res
