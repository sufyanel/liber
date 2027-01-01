"""Stock analytics and the checks built on them.

Inventory problems are not only errors Odoo raises. Records drift from the
shelf (counts that keep correcting the same product, stock that never moves
while orders ship short), stock ages or piles up beyond what is used, vendors
deliver late or too much, and customers get their orders in parts. These
figures come from the done stock moves of a period, the stock records and
the reordering rules.
"""
import logging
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
        # Counts: every applied count leaves a done move, with quantity 0 when it matched.
        cr.execute("""
            SELECT m.product_id, COUNT(*),
                   COUNT(*) FILTER (WHERE m.quantity <> 0 AND EXISTS (
                       SELECT 1 FROM stock_move e
                        WHERE e.product_id = m.product_id AND e.state = 'done' AND e.id < m.id AND e.quantity <> 0
                          AND (e.location_id = CASE WHEN dst.usage = 'internal' THEN dst.id ELSE src.id END
                               OR e.location_dest_id = CASE WHEN dst.usage = 'internal' THEN dst.id ELSE src.id END))),
                   SUM(CASE WHEN dst.usage = 'internal' THEN m.product_qty ELSE -m.product_qty END),
                   SUM(m.product_qty),
                   SUM(CASE WHEN dst.usage <> 'internal' THEN m.product_qty ELSE 0 END),
                   ARRAY_AGG(DISTINCT m.create_uid)
              FROM stock_move m
              JOIN stock_location src ON src.id = m.location_id
              JOIN stock_location dst ON dst.id = m.location_dest_id
             WHERE m.company_id = %(company)s AND m.state = 'done' AND m.is_inventory
               AND (src.usage = 'internal' OR dst.usage = 'internal') AND m.date >= %(since)s
             GROUP BY m.product_id""", {'since': since, 'company': company.id})
        for pid, count, nonzero, net, gross, loss, users in cr.fetchall():
            r = row(pid)
            r.update(adj_count=count, adj_nonzero=nonzero, adj_net=net or 0.0, adj_gross=gross or 0.0,
                     adj_loss=loss or 0.0, users=set(users or []))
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
        valued = 'total_value' in products._fields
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
        if valued and products:
            ctx = products.with_context(allowed_company_ids=[company.id])
            for product in ctx:
                stats[product.id]['value'] = product.total_value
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
                           user=move.create_uid.name, ref=move.reference or move.name),
                'cause': t("A correction this large usually means a receipt or a delivery was recorded wrongly or "
                           "not at all, a wrong product or unit was counted, or stock was lost."),
                'impact': t("Everything decided on the old quantity (orders promised, purchases skipped) was wrong, "
                            "and the value changed in the books."),
                'action': t("Check the moves just before this count for the missing or wrong transaction, and "
                            "confirm the count with a second person if it was a loss."),
                'product_id': product.id, 'location_id': internal.id, 'move_id': move.id,
                'company_id': move.company_id.id, 'res_model': 'stock.move', 'res_id': move.id,
                'record_name': move.reference or move.name,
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
        for (vendor, company), (late, receipts) in by_vendor.items():
            if not late or len(late) / len(receipts) < 0.2:
                continue
            days = [(p.date_done - p.scheduled_date).days for p in late]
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
            })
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
                    'fix': 'open_record',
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
                if op.product_id.uom_id.compare(op.qty_on_hand, op.product_max_qty * factor) <= 0:
                    continue
                r = stats.get(op.product_id.id, {})
                res.append({
                    'message': t("%(product)s in %(wh)s: %(qty)s on hand, %(times)s times the reordering maximum of "
                                 "%(max)s.", product=op.product_id.display_name, wh=op.warehouse_id.name,
                                 qty=qty_text(op.qty_on_hand), times=round(op.qty_on_hand / op.product_max_qty, 1),
                                 max=qty_text(op.product_max_qty)),
                    'facts': t("Rule %(rule)s. Stock value %(value)s.", rule=op.name,
                               value=self._money(company, r.get('value', 0.0))),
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
        # Inventory accuracy: counts that matched the system / all counts.
        cr.execute("""
            SELECT COUNT(*), COUNT(*) FILTER (WHERE m.quantity = 0)
              FROM stock_move m
              JOIN stock_location src ON src.id = m.location_id
              JOIN stock_location dst ON dst.id = m.location_dest_id
             WHERE m.company_id IN %s AND m.state = 'done' AND m.is_inventory AND m.date >= %s
               AND (src.usage = 'internal' OR dst.usage = 'internal')
               AND EXISTS (SELECT 1 FROM stock_move e
                            WHERE e.product_id = m.product_id AND e.state = 'done' AND e.id < m.id AND e.quantity <> 0
                              AND (e.location_id = CASE WHEN dst.usage = 'internal' THEN dst.id ELSE src.id END
                                   OR e.location_dest_id = CASE WHEN dst.usage = 'internal' THEN dst.id ELSE src.id END))
        """, (ids, since))
        counts, matched = cr.fetchone()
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
