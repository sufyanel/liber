"""Stock analytics and the checks built on them.

Inventory problems are not only errors Odoo raises. Records drift from the
shelf (counts that keep correcting the same product, stock that never moves
while orders ship short), stock ages or piles up beyond what is used, vendors
deliver late or too much, and customers get their orders in parts. These
figures come from the done stock moves of a period, the stock records and
the reordering rules.
"""
import logging
import math
from datetime import timedelta

from odoo import api, fields, models

from .doctor_engine import qty_text

_logger = logging.getLogger(__name__)


class PrismaDoctorEngine(models.AbstractModel):
    _inherit = 'prisma.doctor.engine'

    # ------------------------------------------------------------------
    # Figures per product
    # ------------------------------------------------------------------
    def _period_days(self):
        return max(int(self._param('period_days', 90) or 90), 7)

    @api.model
    def _product_stats(self, company):
        """Figures per product for ``company``, from done moves and stock records."""
        cache = self.env.context.get('prisma_doctor_stats_cache')
        if cache is not None and company.id in cache:
            return cache[company.id]
        cr = self.env.cr
        self.env.flush_all()
        period = self._period_days()
        since = fields.Datetime.now() - timedelta(days=period)
        stats = {}

        def row(pid):
            return stats.setdefault(pid, {
                'on_hand': 0.0, 'out_qty': 0.0, 'in_qty': 0.0, 'last_out': False, 'last_in': False,
                'adj_count': 0, 'adj_nonzero': 0, 'adj_net': 0.0, 'adj_gross': 0.0, 'scrap_qty': 0.0, 'first_in': False,
                'users': set(),
            })

        cr.execute("""
            SELECT q.product_id, SUM(q.quantity)
              FROM stock_quant q JOIN stock_location l ON l.id = q.location_id
             WHERE q.company_id = %s AND l.usage = 'internal'
             GROUP BY q.product_id""", (company.id,))
        for pid, qty in cr.fetchall():
            row(pid)['on_hand'] = qty or 0.0
        # First arrival of any kind (receipt, production, count) into an internal location.
        cr.execute("""
            SELECT m.product_id, MIN(m.date)
              FROM stock_move m JOIN stock_location dst ON dst.id = m.location_dest_id
              JOIN stock_location src ON src.id = m.location_id
             WHERE m.company_id = %s AND m.state = 'done' AND dst.usage = 'internal' AND src.usage <> 'internal'
               AND m.quantity <> 0
             GROUP BY m.product_id""", (company.id,))
        for pid, first in cr.fetchall():
            row(pid)['first_in'] = first
        # Consumption: to customers, production or consumption, not counts or scrap.
        cr.execute("""
            SELECT m.product_id,
                   SUM(CASE WHEN m.date >= %(since)s THEN m.product_qty ELSE 0 END),
                   MAX(m.date)
              FROM stock_move m
              JOIN stock_location src ON src.id = m.location_id
              JOIN stock_location dst ON dst.id = m.location_dest_id
             WHERE m.company_id = %(company)s AND m.state = 'done' AND src.usage = 'internal'
               AND dst.usage IN ('customer', 'production') AND NOT COALESCE(m.is_inventory, false)
               AND NOT COALESCE(m.is_scrap, false)
             GROUP BY m.product_id""", {'since': since, 'company': company.id})
        for pid, qty, last in cr.fetchall():
            r = row(pid)
            r['out_qty'], r['last_out'] = qty or 0.0, last
        cr.execute("""
            SELECT m.product_id,
                   SUM(CASE WHEN m.date >= %(since)s THEN m.product_qty ELSE 0 END),
                   MAX(m.date)
              FROM stock_move m
              JOIN stock_location src ON src.id = m.location_id
              JOIN stock_location dst ON dst.id = m.location_dest_id
             WHERE m.company_id = %(company)s AND m.state = 'done' AND dst.usage = 'internal'
               AND src.usage IN ('supplier', 'production') AND NOT COALESCE(m.is_inventory, false)
             GROUP BY m.product_id""", {'since': since, 'company': company.id})
        for pid, qty, last in cr.fetchall():
            r = row(pid)
            r['in_qty'], r['last_in'] = qty or 0.0, last
        # Counts: every applied count leaves a done move, with quantity 0 when it matched. A count is a
        # correction only when stock was there before it (the first count just sets the opening stock).
        recount = self._recount_flags(company, since)
        cr.execute("""
            SELECT m.id, m.product_id, m.quantity, m.product_qty, dst.usage = 'internal', m.create_uid
              FROM stock_move m
              JOIN stock_location src ON src.id = m.location_id
              JOIN stock_location dst ON dst.id = m.location_dest_id
             WHERE m.company_id = %(company)s AND m.state = 'done' AND m.is_inventory
               AND (src.usage = 'internal' OR dst.usage = 'internal') AND m.date >= %(since)s""",
                   {'since': since, 'company': company.id})
        for mid, pid, quantity, product_qty, into, uid in cr.fetchall():
            r = row(pid)
            r['adj_count'] += 1
            if quantity and recount.get(mid):
                r['adj_nonzero'] += 1
            r['adj_net'] += (product_qty or 0.0) if into else -(product_qty or 0.0)
            r['adj_gross'] += product_qty or 0.0
            if not into:
                r['adj_loss'] = r.get('adj_loss', 0.0) + (product_qty or 0.0)
            r['users'].add(uid)
        cr.execute("""
            SELECT m.product_id, SUM(m.product_qty)
              FROM stock_move m
             WHERE m.company_id = %(company)s AND m.state = 'done' AND m.is_scrap AND m.date >= %(since)s
             GROUP BY m.product_id""", {'since': since, 'company': company.id})
        for pid, qty in cr.fetchall():
            row(pid)['scrap_qty'] = qty or 0.0
        # Keep only stored products, add cost, value, days of supply, turnover and ABC class.
        products = self.env['product.product'].sudo().with_company(company).with_context(active_test=False).browse(
            list(stats)).filtered('is_storable')
        today = fields.Datetime.now()
        for product in products:
            r = stats[product.id]
            cost = product.standard_price or 0.0
            r['cost'] = cost
            r['value'] = r['on_hand'] * cost
            daily = r['out_qty'] / period
            r['daily'] = daily
            r['days_of_supply'] = (r['on_hand'] / daily) if daily > 0 else (9999.0 if r['on_hand'] > 0 else 0.0)
            r['turnover'] = (r['out_qty'] * 365.0 / period / r['on_hand']) if r['on_hand'] > 0 else 0.0
            r['days_since_out'] = (today - r['last_out']).days if r['last_out'] else False
            r['days_since_in'] = (today - r['last_in']).days if r['last_in'] else False
            r['days_since_first'] = (today - r['first_in']).days if r['first_in'] else False
            r['out_value'] = r['out_qty'] * cost
        for pid in set(stats) - set(products.ids):
            stats.pop(pid)
        # ABC by consumption value: A up to 80 percent, B up to 95 percent, C the rest.
        ranked = sorted(stats.items(), key=lambda kv: kv[1]['out_value'], reverse=True)
        total = sum(r['out_value'] for _pid, r in ranked) or 0.0
        running = 0.0
        for _pid, r in ranked:
            if r['out_value'] <= 0:
                r['abc'] = 'c' if r['on_hand'] > 0 else False
                continue
            running += r['out_value']
            share = running / total if total else 1
            r['abc'] = 'a' if share <= 0.8 else 'b' if share <= 0.95 else 'c'
        if cache is not None:
            cache[company.id] = stats
        return stats

    @api.model
    def _product_values(self, company):
        """Odoo's own value, average cost and quantity of every stored product, computed once per scan."""
        cache = self.env.context.get('prisma_doctor_stats_cache')
        key = ('values', company.id)
        if cache is not None and key in cache:
            return cache[key]
        Product = self.env['product.product'].sudo().with_company(company).with_context(
            allowed_company_ids=[company.id])
        products = Product.search([('is_storable', '=', True), '|', ('company_id', '=', False),
                                   ('company_id', '=', company.id)])
        names = ['qty_available', 'standard_price'] + [f for f in ('total_value', 'avg_cost') if f in Product._fields]
        values = {}
        for start in range(0, len(products), 2000):
            for row in products[start:start + 2000].read(names):
                values[row['id']] = {'qty': row['qty_available'], 'cost': row['standard_price'],
                                     'value': row.get('total_value', row['qty_available'] * row['standard_price']),
                                     'avg': row.get('avg_cost', row['standard_price'])}
        if cache is not None:
            cache[key] = values
        return values

    @api.model
    def _inventory_gap(self, company):
        """The two sides of Odoo 20's Inventory Valuation report, per account, read once per scan."""
        cache = self.env.context.get('prisma_doctor_stats_cache')
        key = ('gap', company.id)
        if cache is not None and key in cache:
            return cache[key]
        result = None
        if hasattr(company, 'get_inventory_accounting_value'):
            try:
                scoped = company.with_company(company)
                result = (scoped.get_inventory_value(), scoped.get_inventory_accounting_value())
            except Exception:  # noqa: BLE001 missing accounts are reported by their own check
                _logger.info("Inventory Doctor could not read the valuation of %s", company.name, exc_info=True)
        if cache is not None:
            cache[key] = result
        return result

    @api.model
    def _recount_flags(self, companies, since):
        """For each count move of the period: True when the location held the product before it.

        One pass per product and location instead of one look back per count, so it stays fast on
        databases with many moves.
        """
        cache = self.env.context.get('prisma_doctor_stats_cache')
        key = ('recount', tuple(companies.ids), str(since)[:13])
        if cache is not None and key in cache:
            return cache[key]
        self.env.cr.execute("""
            WITH counts AS (
                SELECT m.id, m.product_id,
                       CASE WHEN dst.usage = 'internal' THEN dst.id ELSE src.id END AS loc
                  FROM stock_move m
                  JOIN stock_location src ON src.id = m.location_id
                  JOIN stock_location dst ON dst.id = m.location_dest_id
                 WHERE m.company_id IN %(companies)s AND m.state = 'done' AND m.is_inventory
                   AND m.date >= %(since)s AND (src.usage = 'internal' OR dst.usage = 'internal')
            ), pairs AS (
                SELECT DISTINCT product_id, loc FROM counts
            ), first_in AS (
                SELECT p.product_id, p.loc, MIN(e.id) AS first_id
                  FROM pairs p
                  JOIN stock_move e ON e.product_id = p.product_id
                                   AND (e.location_id = p.loc OR e.location_dest_id = p.loc)
                 WHERE e.state = 'done' AND e.quantity <> 0
                 GROUP BY p.product_id, p.loc
            )
            SELECT c.id, COALESCE(f.first_id < c.id, false)
              FROM counts c LEFT JOIN first_in f ON f.product_id = c.product_id AND f.loc = c.loc
        """, {'companies': tuple(companies.ids) or (0,), 'since': since})
        flags = dict(self.env.cr.fetchall())
        if cache is not None:
            cache[key] = flags
        return flags

    def _stock_class(self, product, r):
        """dead, slow, excess, normal or none, with the thresholds from the settings."""
        dead_days = self._param('dead_days', 180)
        slow_days = self._param('slow_days', 180)
        uom = product.uom_id
        if uom.compare(r['on_hand'], 0) <= 0:
            return 'none'
        first = r.get('days_since_first')
        old_enough = (first is not False and first is not None and first >= dead_days) and \
            (r['days_since_in'] is False or r['days_since_in'] >= dead_days)
        if (r['days_since_out'] is False or r['days_since_out'] >= dead_days) and old_enough:
            return 'dead'
        if r['out_qty'] > 0 and r['days_of_supply'] >= slow_days:
            return 'slow'
        return 'normal'

    def _money(self, company, amount):
        return company.currency_id.format(amount or 0.0)

    # ------------------------------------------------------------------
    # Accuracy
    # ------------------------------------------------------------------
    def _product_count_variance(self, companies):
        t = self.env._
        res = []
        period = self._period_days()
        minimum = self._param('count_variance_min', 2)
        Users = self.env['res.users'].sudo()
        for company in companies:
            for pid, r in self._product_stats(company).items():
                if r['adj_nonzero'] < minimum:
                    continue
                product = self.env['product.product'].browse(pid).with_company(company)
                uom = product.uom_id
                users = Users.browse([u for u in r['users'] if u]).mapped('name')
                res.append({
                    'message': t("%(product)s: the count corrected the stock %(count)s times in %(days)s days.",
                                 product=product.display_name, count=r['adj_nonzero'], days=period),
                    'facts': t("%(count)s counts, %(diff)s corrections after the first stock. Removed by counts "
                               "%(loss)s %(uom)s, worth %(value)s; net change %(net)s. Counted by %(users)s.",
                               count=r['adj_count'], diff=r['adj_nonzero'], loss=qty_text(r.get('adj_loss', 0.0)),
                               uom=uom.name, value=self._money(company, r.get('adj_loss', 0.0) * r['cost']),
                               net=qty_text(r['adj_net']),
                               users=', '.join(users[:4]) or '-'),
                    'cause': t("When the same product keeps needing corrections, the error is in the process, not "
                               "the count: receipts entered without checking, picks from the wrong bin, units of "
                               "measure mixed up (box against piece), or loss that is not recorded."),
                    'impact': t("Availability and replenishment work from a quantity that is wrong between counts; "
                                "a negative net change is shrinkage that hits the margin."),
                    'action': t("Look at the moves between two counts to find where the difference appears (receipt, "
                                "pick or return), check the units of measure and the bin, and count it more often "
                                "until it stays right."),
                    'product_id': pid, 'company_id': company.id,
                })
        return res

    def _product_large_adjustment(self, companies):
        t = self.env._
        res = []
        since = fields.Datetime.now() - timedelta(days=self._period_days())
        share = self._param('large_adjustment_share', 25) / 100.0
        moves = self.env['stock.move'].sudo().search([
            ('company_id', 'in', companies.ids), ('state', '=', 'done'), ('is_inventory', '=', True),
            ('date', '>=', since), ('quantity', '!=', 0)], order='date desc', limit=3000)
        Quant = self.env['stock.quant'].sudo()
        for move in moves:
            internal = move.location_dest_id if move.location_dest_id.usage == 'internal' else move.location_id
            if internal.usage != 'internal':
                continue
            product = move.product_id.with_company(move.company_id)
            on_hand = sum(Quant.search([('product_id', '=', product.id), ('location_id', '=', internal.id)])
                          .mapped('quantity'))
            before = on_hand - (move.product_qty if move.location_dest_id == internal else -move.product_qty)
            base = max(abs(before), abs(on_hand), 1.0)
            if move.product_qty / base < share:
                continue
            # An opening count (first stock of the product here) is not a correction.
            earlier = self.env['stock.move'].sudo().search_count([
                ('product_id', '=', product.id), ('state', '=', 'done'), ('id', '<', move.id), ('quantity', '!=', 0),
                '|', ('location_id', '=', internal.id), ('location_dest_id', '=', internal.id)], limit=1)
            if not earlier:
                continue
            sign = '+' if move.location_dest_id == internal else '-'
            res.append({
                'message': t("%(product)s in %(location)s: a count changed the stock by %(sign)s%(qty)s %(uom)s on "
                             "%(date)s.", product=product.display_name, location=internal.display_name, sign=sign,
                             qty=qty_text(move.product_qty), uom=product.uom_id.name, date=self._date_text(move.date)),
                'facts': t("About %(qty)s before, %(after)s now. Worth %(value)s. By %(user)s, reference %(ref)s.",
                           qty=qty_text(before), after=qty_text(on_hand),
                           value=self._money(move.company_id, move.product_qty * product.standard_price),
                           user=move.create_uid.name, ref=move.reference or move.display_name),
                'cause': t("A correction this large usually means a receipt or a delivery was recorded wrongly or "
                           "not at all, a wrong product or unit was counted, or stock was lost."),
                'impact': t("Everything decided on the old quantity (orders promised, purchases skipped) was wrong, "
                            "and the value changed in the books."),
                'action': t("Check the moves just before this count for the missing or wrong transaction, and "
                            "confirm the count with a second person if it was a loss."),
                'product_id': product.id, 'location_id': internal.id, 'move_id': move.id,
                'company_id': move.company_id.id, 'res_model': 'stock.move', 'res_id': move.id,
                'record_name': move.reference or move.display_name,
            })
        return res

    def _product_phantom_stock(self, companies):
        """Stock on record that orders do not find: deliveries shipped in parts while stock showed."""
        t = self.env._
        res = []
        since = fields.Datetime.now() - timedelta(days=self._period_days())
        Picking = self.env['stock.picking'].sudo()
        backorders = Picking.search([
            ('company_id', 'in', companies.ids), ('picking_type_code', '=', 'outgoing'), ('backorder_id', '!=', False),
            ('create_date', '>=', since)])
        by_product = {}
        for bo in backorders:
            for move in bo.move_ids.filtered(lambda m: m.state not in ('cancel',)):
                by_product.setdefault((move.product_id, bo.company_id), []).append(bo)
        for (product, company), pickings in by_product.items():
            r = self._product_stats(company).get(product.id)
            if not r or product.uom_id.compare(r['on_hand'], 0) <= 0:
                continue
            origins = pickings and Picking.browse([p.backorder_id.id for p in pickings])
            res.append({
                'message': t("%(product)s: %(on_hand)s %(uom)s on record, yet %(count)s deliveries left part of it "
                             "behind.", product=product.display_name, on_hand=qty_text(r['on_hand']),
                             uom=product.uom_id.name, count=len(pickings)),
                'facts': t("Deliveries shipped in parts: %(list)s. Last count corrections: %(adj)s.",
                           list=', '.join(origins.mapped('name')[:8]), adj=r['adj_nonzero']),
                'cause': t("When the system shows stock but the picker validates less, the stock is often not where "
                           "the record says (phantom stock): misplaced, already gone, or received in another unit."),
                'impact': t("Customers get partial deliveries and the reordering rule does not order, because the "
                            "record says there is stock."),
                'action': t("Count this product in its locations now, then check where it is stored and how it was "
                            "received."),
                'product_id': product.id, 'company_id': company.id, 'related_picking_ids': origins.ids,
            })
        return res

    def _product_scrap_rate(self, companies):
        t = self.env._
        res = []
        limit = self._param('scrap_share', 5) / 100.0
        for company in companies:
            for pid, r in self._product_stats(company).items():
                moved = r['out_qty'] + r['scrap_qty']
                if not r['scrap_qty'] or not moved or r['scrap_qty'] / moved < limit:
                    continue
                product = self.env['product.product'].browse(pid).with_company(company)
                res.append({
                    'message': t("%(product)s: %(share)s%% of what left stock was scrapped.",
                                 product=product.display_name, share=round(100 * r['scrap_qty'] / moved)),
                    'facts': t("Scrapped %(scrap)s, used or sold %(out)s %(uom)s in %(days)s days; scrap worth "
                               "%(value)s.", scrap=qty_text(r['scrap_qty']), out=qty_text(r['out_qty']),
                               uom=product.uom_id.name, days=self._period_days(),
                               value=self._money(company, r['scrap_qty'] * r['cost'])),
                    'cause': t("A high scrap share points to damage in storage or handling, expiry, or a quality "
                               "problem with a vendor."),
                    'impact': t("Each scrapped unit is a loss at full cost."),
                    'action': t("Read the scrap reasons and locations, and check storage, handling and the vendor."),
                    'product_id': pid, 'company_id': company.id,
                })
        return res

    # ------------------------------------------------------------------
    # Availability
    # ------------------------------------------------------------------
    def _order_short_shipped(self, companies):
        t = self.env._
        res = []
        since = fields.Datetime.now() - timedelta(days=self._period_days())
        Picking = self.env['stock.picking'].sudo()
        done = Picking.search([('company_id', 'in', companies.ids), ('picking_type_code', '=', 'outgoing'),
                               ('state', '=', 'done'), ('date_done', '>=', since)])
        by_product = {}
        for picking in done:
            if not picking.backorder_ids:
                continue
            for move in picking.backorder_ids.move_ids:
                by_product.setdefault((move.product_id, picking.company_id), set()).add(picking.id)
        for (product, company), ids in by_product.items():
            pickings = Picking.browse(sorted(ids))
            res.append({
                'message': t("%(product)s: %(count)s deliveries went out incomplete in the last %(days)s days.",
                             product=product.display_name, count=len(pickings), days=self._period_days()),
                'facts': t("Delivered in parts: %(list)s.", list=', '.join(pickings.mapped('name')[:10])),
                'cause': t("Each was validated with less than ordered and Odoo created a backorder for the rest: the "
                           "stock was not reserved in time or not found on the shelf."),
                'impact': t("Customers wait for the rest and you pay shipping twice."),
                'action': t("See whether the stock was short (replenishment) or on record but not found (count it), "
                            "and raise the minimum of the reordering rule if it runs out before resupply."),
                'product_id': product.id, 'company_id': company.id, 'related_picking_ids': pickings.ids,
            })
        return res

    def _order_late_delivery(self, companies):
        t = self.env._
        res = []
        since = fields.Datetime.now() - timedelta(days=self._period_days())
        tolerance = timedelta(days=self._param('late_days', 1))
        Picking = self.env['stock.picking'].sudo()
        done = Picking.search([('company_id', 'in', companies.ids), ('picking_type_code', '=', 'outgoing'),
                               ('state', '=', 'done'), ('date_done', '>=', since)])
        late_by_type = {}
        for picking in done:
            entry = late_by_type.setdefault(picking.picking_type_id, [Picking, Picking])
            entry[1] |= picking
            due = picking.date_deadline or picking.scheduled_date
            if due and picking.date_done and picking.date_done > due + tolerance:
                entry[0] |= picking
        for ptype, (late, all_done) in late_by_type.items():
            if not late or len(late) / len(all_done) < 0.1:
                continue
            days = [(p.date_done - (p.date_deadline or p.scheduled_date)).days for p in late]
            on_time = 100 - round(100.0 * len(late) / len(all_done)) if all_done else 100
            res.append({
                'message': t("%(type)s: %(count)s of %(total)s deliveries left late (%(rate)s%% on time).",
                             type=ptype.display_name, count=len(late), total=len(all_done), rate=on_time),
                'facts': t("Average delay %(avg)s days, longest %(max)s. Late: %(list)s.",
                           avg=round(sum(days) / len(days), 1), max=max(days),
                           list=', '.join(late.sorted(lambda p: p.date_done, reverse=True).mapped('name')[:8])),
                'cause': t("A delivery is late when it is validated after its deadline (or scheduled date): stock "
                           "arrived late, it waited for an earlier step, or the team could not keep up."),
                'impact': t("Customers receive late; promised dates lose meaning."),
                'action': t("Open the late deliveries and look at what they waited for: not reserved (replenishment), "
                            "an earlier step, or nothing (team capacity)."),
                'company_id': ptype.company_id.id, 'res_model': 'stock.picking.type', 'res_id': ptype.id,
                'record_name': ptype.display_name, 'related_picking_ids': late.ids,
            })
        return res

    # ------------------------------------------------------------------
    # Replenishment
    # ------------------------------------------------------------------
    def _order_vendor_late(self, companies):
        t = self.env._
        res = []
        since = fields.Datetime.now() - timedelta(days=self._period_days())
        tolerance = timedelta(days=self._param('late_days', 1))
        Picking = self.env['stock.picking'].sudo()
        done = Picking.search([('company_id', 'in', companies.ids), ('picking_type_code', '=', 'incoming'),
                               ('state', '=', 'done'), ('date_done', '>=', since), ('partner_id', '!=', False)])
        by_vendor = {}
        for picking in done:
            vendor = picking.partner_id.commercial_partner_id
            entry = by_vendor.setdefault((vendor, picking.company_id), [Picking, Picking])
            entry[1] |= picking
            if picking.scheduled_date and picking.date_done > picking.scheduled_date + tolerance:
                entry[0] |= picking
        Info = self.env['product.supplierinfo'].sudo()
        for (vendor, company), (late, receipts) in by_vendor.items():
            if not late or len(late) / len(receipts) < 0.2:
                continue
            days = [(p.date_done - p.scheduled_date).days for p in late]
            # What the vendor really needs: from the purchase confirmation to the receipt.
            leads = []
            for picking in receipts:
                order = picking.purchase_id if 'purchase_id' in picking._fields else False
                if order and order.date_approve:
                    leads.append(max((picking.date_done - order.date_approve).days, 0))
            infos = Info.search([('partner_id', 'in', vendor.child_ids.ids + [vendor.id]),
                                 ('company_id', 'in', (False, company.id))])
            configured = max(infos.mapped('delay') or [0])
            measured = math.ceil(sum(leads) / len(leads)) if leads else 0
            cure = {'fix': 'open_record', 'keep_fix': True}
            if measured and infos:
                if configured >= measured:
                    # The lead time was already corrected; the late receipts are from before.
                    continue
                cure = {'fix': 'set_vendor_lead', 'cure_value': measured}
            res.append({
                'message': t("%(vendor)s: %(late)s of %(total)s receipts arrived late.", vendor=vendor.display_name,
                             late=len(late), total=len(receipts)),
                'facts': t("Average delay %(avg)s days, longest %(max)s. Late receipts: %(list)s.",
                           avg=round(sum(days) / len(days), 1), max=max(days), list=', '.join(late.mapped('name')[:8])),
                'cause': t("The expected date of a receipt comes from the vendor lead time on the product. Receipts "
                           "later than that mean the lead time is too short or the vendor is unreliable."),
                'impact': t("Reordering rules order too late, so stock runs out before the goods arrive."),
                'action': t("Set the real lead time on the vendor line of the products (Purchase tab), or raise the "
                            "minimum of their reordering rules to cover the delay."),
                'company_id': company.id, 'res_model': 'res.partner', 'res_id': vendor.id,
                'record_name': vendor.display_name, 'related_picking_ids': late.ids,
                **cure,
            })
            if cure.get('cure_value'):
                res[-1]['facts'] += ' ' + t("From purchase confirmation to receipt it took %(measured)s days on "
                                            "average; the vendor lead time in Odoo is %(configured)s days.",
                                            measured=measured, configured=configured)
        return res

    def _order_over_received(self, companies):
        t = self.env._
        if 'purchase.order.line' not in self.env:
            return []
        res = []
        since = fields.Datetime.now() - timedelta(days=self._period_days())
        lines = self.env['purchase.order.line'].sudo().search([
            ('order_id.state', 'in', ('purchase', 'done')), ('company_id', 'in', companies.ids),
            ('product_id.is_storable', '=', True), ('display_type', '=', False), ('write_date', '>=', since)])
        for line in lines:
            uom = line.uom_id
            if uom.compare(line.qty_received, line.product_qty) <= 0:
                continue
            res.append({
                'message': t("%(order)s: %(product)s, %(received)s received for %(ordered)s ordered.",
                             order=line.order_id.name, product=line.product_id.display_name,
                             received=qty_text(line.qty_received), ordered='%s %s' % (qty_text(line.product_qty), uom.name)),
                'facts': t("Over by %(diff)s %(uom)s. Vendor %(vendor)s.", diff=qty_text(line.qty_received - line.product_qty),
                           uom=uom.name, vendor=line.order_id.partner_id.display_name),
                'cause': t("The receipt was validated with more than ordered: the vendor sent more, or the receipt "
                           "was entered in the wrong unit or counted twice."),
                'impact': t("If the goods are not really there, stock is overstated (phantom stock). If they are, you "
                            "will be billed for more than ordered."),
                'action': t("Check the delivery note against the receipt; if the extra is real, accept or return it "
                            "with the vendor."),
                'product_id': line.product_id.id, 'company_id': line.company_id.id,
                'res_model': 'purchase.order', 'res_id': line.order_id.id, 'record_name': line.order_id.name,
            })
        return res

    def _product_min_too_low(self, companies):
        t = self.env._
        res = []
        for company in companies:
            stats = self._product_stats(company)
            for op in self.env['stock.warehouse.orderpoint'].sudo().search([('company_id', '=', company.id),
                                                                           ('product_id.active', '=', True)]):
                r = stats.get(op.product_id.id)
                if not r or r['daily'] <= 0 or not op.lead_days:
                    continue
                need = r['daily'] * op.lead_days
                if op.product_id.uom_id.compare(op.product_min_qty, need) >= 0:
                    continue
                res.append({
                    'message': t("%(product)s: the minimum %(min)s covers less than the %(lead)s days it takes to "
                                 "resupply (about %(need)s used meanwhile).", product=op.product_id.display_name,
                                 min=qty_text(op.product_min_qty), lead=op.lead_days, need=qty_text(need)),
                    'facts': t("Used %(daily)s %(uom)s a day over the last %(days)s days. Lead time Odoo counts: %(lead)s "
                               "days. Rule %(rule)s: min %(min)s, max %(max)s.", daily=qty_text(r['daily']),
                               uom=op.product_id.uom_id.name, days=self._period_days(), lead=op.lead_days,
                               rule=op.name, min=qty_text(op.product_min_qty), max=qty_text(op.product_max_qty)),
                    'cause': t("A reordering rule orders when the forecast drops below the minimum. If the minimum is "
                               "lower than what is used during the lead time, stock runs out before the order arrives."),
                    'impact': t("Recurring stockouts and partial deliveries on this product."),
                    'action': t("Raise the minimum to at least %(need)s (use during lead time) plus a safety margin.",
                                need=qty_text(need)),
                    'product_id': op.product_id.id, 'location_id': op.location_id.id, 'company_id': company.id,
                    'res_model': 'stock.warehouse.orderpoint', 'res_id': op.id, 'record_name': op.name,
                    'fix': 'raise_minimum', 'cure_value': math.ceil(need),
                    'quantity': need - op.product_min_qty,
                })
        return res

    # ------------------------------------------------------------------
    # Aging
    # ------------------------------------------------------------------
    def _product_dead_stock(self, companies):
        t = self.env._
        res = []
        dead_days = self._param('dead_days', 180)
        for company in companies:
            for pid, r in self._product_stats(company).items():
                product = self.env['product.product'].browse(pid).with_company(company)
                if self._stock_class(product, r) != 'dead':
                    continue
                last = self._date_text(r['last_out']) if r['last_out'] else t('never')
                res.append({
                    'message': t("%(product)s: %(qty)s %(uom)s worth %(value)s has not moved for over %(days)s days.",
                                 product=product.display_name, qty=qty_text(r['on_hand']), uom=product.uom_id.name,
                                 value=self._money(company, r['value']), days=dead_days),
                    'facts': t("Last used or sold: %(last)s. Last received: %(lin)s.", last=last,
                               lin=self._date_text(r['last_in']) if r['last_in'] else t('never')),
                    'cause': t("Nothing was delivered or consumed for this product in the period: it is obsolete, "
                               "replaced by another product, or the stock on record is not real."),
                    'impact': t("The stock ties up cash and space, and carrying it costs every year (storage, insurance, "
                                "capital); it may have to be written off."),
                    'action': t("Decide: sell it off, return it to the vendor, use it elsewhere, or scrap it; count it "
                                "first if you doubt it is there. Archive the product or remove it from replenishment."),
                    'product_id': pid, 'company_id': company.id,
                })
        return res

    def _product_slow_moving(self, companies):
        t = self.env._
        res = []
        for company in companies:
            for pid, r in self._product_stats(company).items():
                product = self.env['product.product'].browse(pid).with_company(company)
                if self._stock_class(product, r) != 'slow':
                    continue
                res.append({
                    'message': t("%(product)s: stock for %(days)s days at the current pace.",
                                 product=product.display_name, days=int(r['days_of_supply'])),
                    'facts': t("On hand %(qty)s %(uom)s worth %(value)s; used %(out)s in the last %(period)s days; "
                               "turnover %(turn)s times a year.", qty=qty_text(r['on_hand']), uom=product.uom_id.name,
                               value=self._money(company, r['value']), out=qty_text(r['out_qty']),
                               period=self._period_days(), turn=round(r['turnover'], 1)),
                    'cause': t("More was bought or made than is used: a reordering maximum set too high, a bulk "
                               "purchase, or demand that dropped."),
                    'impact': t("Cash and space are tied up far beyond need and the risk of obsolescence grows."),
                    'action': t("Stop replenishing until the stock comes down, lower the reordering rule, or promote "
                                "the product."),
                    'product_id': pid, 'company_id': company.id,
                })
        return res

    def _product_excess_stock(self, companies):
        t = self.env._
        res = []
        factor = self._param('excess_factor', 150) / 100.0
        for company in companies:
            stats = self._product_stats(company)
            for op in self.env['stock.warehouse.orderpoint'].sudo().search([('company_id', '=', company.id),
                                                                           ('product_max_qty', '>', 0)]):
                uom = op.product_id.uom_id
                if uom.compare(op.qty_on_hand, op.product_max_qty * factor) <= 0 or \
                        uom.compare(op.qty_forecast, op.product_max_qty * factor) <= 0:
                    continue
                r = stats.get(op.product_id.id, {})
                res.append({
                    'message': t("%(product)s in %(wh)s: %(qty)s on hand, %(times)s times the reordering maximum of "
                                 "%(max)s.", product=op.product_id.display_name, wh=op.warehouse_id.name,
                                 qty=qty_text(op.qty_on_hand), times=round(op.qty_on_hand / op.product_max_qty, 1),
                                 max=qty_text(op.product_max_qty)),
                    'facts': t("Rule %(rule)s. Forecast after open orders %(forecast)s. Stock value %(value)s.",
                               rule=op.name, forecast=qty_text(op.qty_forecast),
                               value=self._money(company, r.get('value', 0.0))),
                    'quantity': op.qty_forecast - op.product_max_qty,
                    'cause': t("Stock above the maximum was ordered by hand, received in excess, or the maximum was "
                               "lowered after buying."),
                    'impact': t("Money and space tied up beyond what the rule says is needed."),
                    'action': t("Hold further purchases, use the excess, or correct the maximum if it is too low."),
                    'product_id': op.product_id.id, 'location_id': op.location_id.id, 'company_id': company.id,
                    'res_model': 'stock.warehouse.orderpoint', 'res_id': op.id, 'record_name': op.name,
                })
        return res

    # ------------------------------------------------------------------
    # Health page figures
    # ------------------------------------------------------------------
    @api.model
    def _kpis(self, companies):
        """The figures of the health page, computed from Odoo's records."""
        period = self._period_days()
        since = fields.Datetime.now() - timedelta(days=period)
        cr = self.env.cr
        self.env.flush_all()
        k = {'period': period}
        ids = tuple(companies.ids)
        # Inventory accuracy: recounts that matched the system / all recounts.
        recount = self._recount_flags(companies, since)
        recounts = [mid for mid, flag in recount.items() if flag]
        matched = 0
        if recounts:
            cr.execute("SELECT COUNT(*) FROM stock_move WHERE id IN %s AND quantity = 0", (tuple(recounts),))
            matched = cr.fetchone()[0]
        counts = len(recounts)
        k['counts'], k['accuracy'] = counts, (round(100.0 * matched / counts, 1) if counts else None)
        # Order fill rate and on time: deliveries done in the period.
        Picking = self.env['stock.picking'].sudo()
        done = Picking.search([('company_id', 'in', companies.ids), ('picking_type_code', '=', 'outgoing'),
                               ('state', '=', 'done'), ('date_done', '>=', since), ('backorder_id', '=', False)])
        complete = done.filtered(lambda p: not p.backorder_ids)
        tolerance = timedelta(days=self._param('late_days', 1))
        on_time = done.filtered(lambda p: not (p.date_deadline or p.scheduled_date)
                                or p.date_done <= (p.date_deadline or p.scheduled_date) + tolerance)
        k['deliveries'] = len(done)
        k['fill_rate'] = round(100.0 * len(complete) / len(done), 1) if done else None
        k['on_time'] = round(100.0 * len(on_time) / len(done), 1) if done else None
        receipts = Picking.search([('company_id', 'in', companies.ids), ('picking_type_code', '=', 'incoming'),
                                   ('state', '=', 'done'), ('date_done', '>=', since)])
        rec_on_time = receipts.filtered(lambda p: not p.scheduled_date or p.date_done <= p.scheduled_date + tolerance)
        k['receipts'] = len(receipts)
        k['vendor_on_time'] = round(100.0 * len(rec_on_time) / len(receipts), 1) if receipts else None
        # Stock levels from the product figures.
        value = out_value = dead = slow = shrink = scrap = 0.0
        dead_n = slow_n = 0
        for company in companies:
            for pid, r in self._product_stats(company).items():
                product = self.env['product.product'].browse(pid)
                value += r['value']
                out_value += r['out_value']
                cls = self._stock_class(product, r)
                if cls == 'dead':
                    dead += r['value']
                    dead_n += 1
                elif cls == 'slow':
                    slow += r['value']
                    slow_n += 1
                shrink += r.get('adj_loss', 0.0) * r['cost']
                scrap += r['scrap_qty'] * r['cost']
        k.update(value=value, dead=dead, dead_n=dead_n, slow=slow, slow_n=slow_n, shrink=shrink, scrap=scrap)
        k['turnover'] = round(out_value * 365.0 / period / value, 1) if value > 0 else None
        k['days_of_supply'] = round(value / (out_value / period)) if out_value > 0 else None
        return k

    # ------------------------------------------------------------------
    # Vital signs: computed by the scan, read by the page
    # ------------------------------------------------------------------
    @api.model
    def _vital_signs(self, company):
        """Every figure of the vital signs page for one company, ready to be saved as JSON."""
        t = self.env._
        self = self.with_context(prisma_doctor_stats_cache=self.env.context.get('prisma_doctor_stats_cache') or {})
        currency = company.currency_id
        k = self._kpis(company)
        Finding = self.env['prisma.doctor.finding'].sudo()
        Picking = self.env['stock.picking'].sudo()
        cdom = [('company_id', '=', company.id)]

        def findings(*codes):
            return Finding.search_count(cdom + [('state', '=', 'open'), ('check_id.code', 'in', codes)])

        def pct(value):
            return '%s%%' % value if value is not None else t('no data')

        def status(value, good, fair, higher=True):
            if value is None:
                return 'none'
            if higher:
                return 'ok' if value >= good else 'warn' if value >= fair else 'bad'
            return 'ok' if value <= good else 'warn' if value <= fair else 'bad'

        open_dom = cdom + [('state', 'not in', ('draft', 'done', 'cancel'))]
        blocked = Picking.search_count(open_dom + [('doctor_status', '=', 'blocked')])
        attention = Picking.search_count(open_dom + [('doctor_status', '=', 'warning')])
        value = k['value']
        share = lambda amount: (' (%s%%)' % round(100.0 * amount / value)) if value else ''  # noqa: E731
        # Odoo's valuation is heavy: use it when this scan read it, otherwise keep the last figure measured.
        cache = self.env.context.get('prisma_doctor_stats_cache') or {}
        if ('gap', company.id) in cache:
            sides = cache[('gap', company.id)]
            gap = (sum(sides[0].values()) - sum(sides[1].values())) if sides else 0.0
        else:
            last = self.env['prisma.doctor.vitals'].sudo().search([('company_id', '=', company.id)], limit=1)
            gap = ((last.data or {}).get('measures', {}).get('gap') or {}).get('raw') or 0.0
        sections = []

        def row(key, label, hint, text, target, state, raw=None):
            return {'key': key, 'label': label, 'hint': hint, 'value': text, 'target': target, 'status': state,
                    'raw': raw}

        sections.append({'area': 'accuracy', 'label': t("Are the records right?"), 'rows': [
            row('accuracy', t("Inventory accuracy"),
                t("Recounts that matched the system, out of %s (first counts left out)", k['counts']),
                pct(k['accuracy']), '97%', status(k['accuracy'], 97, 90), k['accuracy']),
            row('shrink', t("Stock lost in counts"), t("Removed by counts in the period, at cost"),
                currency.format(k['shrink']), '', 'warn' if k['shrink'] else 'ok', k['shrink']),
            row('scrap', t("Scrap"), t("Scrapped in the period, at cost"),
                currency.format(k['scrap']), '', 'warn' if k['scrap'] else 'ok', k['scrap']),
            row('records', t("Stock records that disagree"),
                t("With their move history, reservations or location"),
                str(findings('quant_vs_moves', 'reservation_mismatch', 'negative_quant', 'quant_in_view')), '0',
                'bad' if findings('quant_vs_moves', 'reservation_mismatch', 'negative_quant', 'quant_in_view')
                else 'ok'),
        ]})
        sections.append({'area': 'availability', 'label': t("Can orders be served?"), 'rows': [
            row('fill_rate', t("Order fill rate"), t("Deliveries that left complete, out of %s", k['deliveries']),
                pct(k['fill_rate']), '95%', status(k['fill_rate'], 95, 85), k['fill_rate']),
            row('on_time', t("On time delivery"), t("Validated by their deadline or scheduled date"),
                pct(k['on_time']), '95%', status(k['on_time'], 95, 85), k['on_time']),
            row('blocked', t("Transfers that cannot be validated"), t("Open transfers with a blocker"),
                str(blocked), '0', 'bad' if blocked else 'ok', blocked),
            row('attention', t("Transfers that need attention"), t("Not reserved, waiting or late"),
                str(attention), '', 'warn' if attention else 'ok', attention),
        ]})
        sections.append({'area': 'replenishment', 'label': t("Does stock come in on time?"), 'rows': [
            row('vendor_on_time', t("Vendor on time"), t("Receipts by their expected date, out of %s", k['receipts']),
                pct(k['vendor_on_time']), '90%', status(k['vendor_on_time'], 90, 75), k['vendor_on_time']),
            row('short', t("Products short for confirmed orders"), t("Per warehouse"),
                str(findings('shortage')), '0', 'warn' if findings('shortage') else 'ok'),
            row('replenish', t("Products Odoo cannot replenish"), t("Scheduler errors and rules that cannot supply"),
                str(findings('replenish_failed', 'no_supply')), '0',
                'bad' if findings('replenish_failed', 'no_supply') else 'ok'),
        ]})
        sections.append({'area': 'aging', 'label': t("Is money tied up?"), 'rows': [
            row('value', t("Stock value"), t("Stored products, all locations"), currency.format(value), '', 'none',
                value),
            row('turnover', t("Turnover"), t("Times a year the stock is used up"),
                ('%sx' % k['turnover']) if k['turnover'] is not None else t('no data'), '', 'none', k['turnover']),
            row('days_of_supply', t("Days of supply"), t("How long the stock lasts at the current pace"),
                str(k['days_of_supply']) if k['days_of_supply'] is not None else t('no data'), '', 'none',
                k['days_of_supply']),
            row('dead', t("Dead stock"), t("%s products with no use for the dead stock period", k['dead_n']),
                currency.format(k['dead']) + share(k['dead']), '', 'warn' if k['dead'] else 'ok', k['dead']),
            row('slow', t("Slow moving stock"), t("%s products lasting longer than the slow period", k['slow_n']),
                currency.format(k['slow']) + share(k['slow']), '', 'warn' if k['slow'] else 'ok', k['slow']),
        ]})
        sections.append({'area': 'valuation', 'label': t("Is the value right?"), 'rows': [
            row('gap', t("Inventory value not in the accounting"), t("Inventory app value minus accounting balance"),
                currency.format(gap), currency.format(0), 'ok' if currency.is_zero(gap) else 'warn', gap),
            row('cost_zero', t("Products valued at zero or below"), t("Stock with no cost or a negative value"),
                str(findings('cost_zero', 'value_sign')), '0',
                'warn' if findings('cost_zero', 'value_sign') else 'ok'),
        ]})
        measures = {r['key']: {'raw': r['raw'], 'text': r['value']} for s in sections for r in s['rows']}
        return {
            'as_of': fields.Date.to_string(fields.Date.context_today(self)),
            'period': k['period'],
            'sections': sections,
            'measures': measures,
        }
