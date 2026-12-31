from collections import defaultdict
from datetime import datetime, time, timedelta

from odoo import api, fields, models
from odoo.exceptions import AccessError

STATUS = [
    ("critical", "Critical"),
    ("order", "Order now"),
    ("soon", "Running out soon"),
    ("ok", "Covered"),
    ("overstock", "Overstock"),
    ("nodemand", "No demand"),
]

NO_DEMAND_COVER = 9999.0


class StockWarehouseOrderpoint(models.Model):
    _inherit = "stock.warehouse.orderpoint"

    prisma_daily_demand = fields.Float(
        string="Average Demand per Day", digits="Product Unit", readonly=True,
        help="Average quantity delivered per day over the demand history period, returns "
             "deducted.")
    prisma_demand_30 = fields.Float(
        string="Sold 30 Days", digits="Product Unit", readonly=True,
        help="Quantity delivered to customers or production in the last 30 days.")
    prisma_days_cover = fields.Float(
        string="Days of Stock", digits=(16, 1), readonly=True,
        help="How many days the forecasted stock lasts at the current daily demand.")
    prisma_stockout_date = fields.Date(
        string="Stockout Date", readonly=True,
        help="First day the projected stock goes below zero, from planned documents or, "
             "when none, from the daily demand.")
    prisma_status = fields.Selection(STATUS, string="Status", readonly=True, index=True)
    prisma_vendor_id = fields.Many2one("res.partner", string="Vendor", readonly=True)
    prisma_unit_cost = fields.Float(string="Unit Cost", readonly=True, digits="Product Price")
    prisma_order_value = fields.Monetary(string="Order Value", readonly=True,
                                         currency_field="prisma_currency_id")
    prisma_currency_id = fields.Many2one(related="company_id.currency_id",
                                         string="Forecast Currency")
    prisma_late_receipts = fields.Integer(string="Late Receipts", readonly=True)
    prisma_refreshed_on = fields.Datetime(string="Forecast Refreshed", readonly=True)

    # ------------------------------------------------------------------

    def _prisma_settings(self, company):
        return {
            "history": max(company.prisma_forecast_history_days or 90, 1),
            "soon": company.prisma_forecast_soon_days or 0,
            "overstock": company.prisma_forecast_overstock_days or 0,
            "draft": company.prisma_forecast_include_draft,
        }

    def _prisma_wh_locations(self, warehouse):
        return self.env["stock.location"].sudo().search(
            [("id", "child_of", warehouse.view_location_id.id)]).ids

    def _prisma_demand(self, products, warehouse, days):
        """Quantity the warehouse delivered per product over the last `days` days,
        returns deducted."""
        Move = self.env["stock.move"].sudo()
        since = datetime.combine(fields.Date.context_today(self) - timedelta(days=days - 1), time.min)
        locs = self._prisma_wh_locations(warehouse)
        base = [("product_id", "in", products.ids), ("state", "=", "done"), ("date", ">=", since)]
        out = dict(Move._read_group(
            base + [("location_id", "in", locs),
                    ("location_dest_id.usage", "in", ("customer", "production"))],
            ["product_id"], ["product_qty:sum"]))
        back = dict(Move._read_group(
            base + [("location_dest_id", "in", locs), ("location_id.usage", "=", "customer")],
            ["product_id"], ["product_qty:sum"]))
        return {p.id: max(out.get(p, 0.0) - back.get(p, 0.0), 0.0) for p in products}

    def _prisma_projection(self, products, warehouse, include_draft):
        """Planned moves per product, as (date, signed qty), plus late receipts."""
        locs = self._prisma_wh_locations(warehouse)
        states = ["waiting", "confirmed", "partially_available", "assigned"]
        if include_draft:
            states.append("draft")
        Move = self.env["stock.move"].sudo()
        common = [("product_id", "in", products.ids), ("state", "in", states),
                  ("product_uom_qty", "!=", 0)]
        incoming = Move.search_read(common + [
            ("location_id", "not in", locs), ("location_dest_id", "in", locs)],
            ["product_id", "date", "product_qty"])
        outgoing = Move.search_read(common + [
            ("location_id", "in", locs), ("location_dest_id", "not in", locs)],
            ["product_id", "date", "product_qty"])
        today = fields.Datetime.now()
        events = defaultdict(list)
        late = defaultdict(int)
        for move in incoming:
            events[move["product_id"][0]].append((move["date"], move["product_qty"]))
            if move["date"] and move["date"] < today:
                late[move["product_id"][0]] += 1
        for move in outgoing:
            events[move["product_id"][0]].append((move["date"], -move["product_qty"]))
        return events, late

    def _prisma_refresh_forecast(self):
        """Recompute the forecast columns of the Replenishment screen."""
        today = fields.Date.context_today(self)
        groups = defaultdict(lambda: self.sudo().browse())
        for op in self.sudo().filtered(lambda o: o.product_id and o.warehouse_id):
            groups[(op.company_id, op.warehouse_id)] |= op
        for (company, warehouse), ops in groups.items():
            settings = self._prisma_settings(company)
            # figures may have changed in this transaction
            self.env["product.product"].invalidate_model(
                ["qty_available", "virtual_available", "free_qty", "incoming_qty", "outgoing_qty"])
            ops.invalidate_recordset(["qty_forecast", "qty_to_order"])
            products = ops.product_id
            demand = self._prisma_demand(products, warehouse, settings["history"])
            demand_30 = self._prisma_demand(products, warehouse, 30)
            events, late = self._prisma_projection(products, warehouse, settings["draft"])
            on_hand = {p.id: p.qty_available for p in products.with_context(
                warehouse_id=warehouse.id)}
            for op in ops:
                product = op.product_id
                daily = demand.get(product.id, 0.0) / settings["history"]
                forecast = op.qty_forecast
                cover = forecast / daily if daily > 0 else NO_DEMAND_COVER
                # first day the planned documents take stock below zero
                stockout = False
                balance = on_hand.get(product.id, 0.0)
                if balance < 0:
                    stockout = today
                for when, qty in sorted(events.get(product.id, []),
                                        key=lambda e: e[0] or datetime.min):
                    balance += qty
                    if balance < 0 and not stockout:
                        day = fields.Date.to_date(when) if when else today
                        stockout = max(day, today)
                if not stockout and daily > 0:
                    stockout = today + timedelta(days=max(int(forecast / daily), 0))
                vendor, cost = self._prisma_vendor_cost(op, company)
                lead = op.lead_days or 0.0
                if forecast < 0 or (stockout and stockout <= today + timedelta(days=lead)):
                    status = "critical"
                elif op.qty_to_order > 0:
                    status = "order"
                elif daily > 0 and cover < lead + settings["soon"]:
                    status = "soon"
                elif daily <= 0:
                    status = "overstock" if op.product_max_qty and forecast > op.product_max_qty \
                        else "nodemand"
                elif settings["overstock"] and cover > settings["overstock"]:
                    status = "overstock"
                else:
                    status = "ok"
                op.write({
                    "prisma_daily_demand": daily,
                    "prisma_demand_30": demand_30.get(product.id, 0.0),
                    "prisma_days_cover": min(cover, NO_DEMAND_COVER),
                    "prisma_stockout_date": stockout,
                    "prisma_status": status,
                    "prisma_vendor_id": vendor.id,
                    "prisma_unit_cost": cost,
                    "prisma_order_value": cost * max(op.qty_to_order, 0.0),
                    "prisma_late_receipts": late.get(product.id, 0),
                    "prisma_refreshed_on": fields.Datetime.now(),
                })
        return True

    def _prisma_vendor_cost(self, orderpoint, company):
        """Preferred vendor and unit cost in the company currency and product unit."""
        product = orderpoint.product_id
        info = product.with_company(company)._select_seller(
            quantity=max(orderpoint.qty_to_order, 1.0), uom_id=product.uom_id) or {}
        vendor = info.get("partner_id") or self.env["res.partner"]
        if not info:
            return vendor, product.with_company(company).standard_price
        price = info.get("price_discounted", 0.0)  # already per product unit
        currency = info.get("currency_id") or company.currency_id
        if currency != company.currency_id:
            price = currency._convert(price, company.currency_id, company,
                                      fields.Date.context_today(self), round=False)
        return vendor, price

    @api.model
    def prisma_refresh_forecast(self, ids=None, domain=None):
        """Called by the Replenishment screen; ids or a domain of orderpoints."""
        if not self.env.user.has_group("stock.group_stock_user"):
            raise AccessError(self.env._("Only inventory users can refresh the forecast."))
        records = self.browse(ids).exists() if ids else self.search(domain or [], limit=5000)
        records.check_access("read")
        records._prisma_refresh_forecast()
        return True

    @api.model
    def _cron_prisma_refresh_forecast(self):
        self.search([])._prisma_refresh_forecast()

    def _get_orderpoint_action(self):
        action = super()._get_orderpoint_action()
        if self.env.company.prisma_forecast_refresh_on_open:
            self.search([("trigger", "=", "manual")])._prisma_refresh_forecast()
        return action
