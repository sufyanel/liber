from psycopg2.extras import execute_values

from odoo import api, fields, models
from odoo.exceptions import AccessError

from . import forecast_engine as engine

LINE_STATUS = [
    ("out", "Out of stock"),
    ("critical", "Critical"),
    ("reorder", "Below reorder point"),
    ("soon", "Running out soon"),
    ("ok", "Covered"),
    ("overstock", "Overstock"),
    ("dead", "Dead stock"),
    ("nodemand", "No demand"),
]
ABC = [("A", "A"), ("B", "B"), ("C", "C")]
XYZ = [("X", "X"), ("Y", "Y"), ("Z", "Z")]


class StockForecastLine(models.Model):
    _name = "prisma.stock.forecast.line"
    _description = "Stock Planning Line"
    _rec_name = "product_id"
    _order = "status_sequence, stockout_date, product_id"

    company_id = fields.Many2one("res.company", string="Company", required=True, index=True,
                                 ondelete="cascade")
    warehouse_id = fields.Many2one("stock.warehouse", string="Warehouse", index=True,
                                   ondelete="cascade",
                                   help="Empty on the line that adds up all warehouses of the company.")
    product_id = fields.Many2one("product.product", string="Product", required=True, index=True,
                                 ondelete="cascade")
    product_tmpl_id = fields.Many2one("product.template", string="Product Template",
                                      ondelete="cascade")
    categ_id = fields.Many2one("product.category", string="Product Category")
    vendor_id = fields.Many2one("res.partner", string="Vendor")
    currency_id = fields.Many2one("res.currency", string="Currency")
    uom_id = fields.Many2one(related="product_id.uom_id", string="Unit")
    default_code = fields.Char(related="product_id.default_code", string="Internal Reference")

    on_hand = fields.Float(string="On Hand", digits="Product Unit", aggregator="sum")
    reserved = fields.Float(string="Reserved", digits="Product Unit", aggregator="sum")
    free_qty = fields.Float(string="Free to Use", digits="Product Unit", aggregator="sum")
    incoming = fields.Float(string="Incoming", digits="Product Unit", aggregator="sum")
    outgoing = fields.Float(string="Outgoing", digits="Product Unit", aggregator="sum")
    forecast = fields.Float(string="Forecasted", digits="Product Unit", aggregator="sum")
    lowest = fields.Float(string="Lowest Point", digits="Product Unit", aggregator="sum",
                          help="Lowest projected stock through the planned documents.")
    late_in = fields.Integer(string="Late Receipts", aggregator="sum")
    late_out = fields.Integer(string="Late Deliveries", aggregator="sum")

    unit_cost = fields.Float(string="Unit Cost", digits="Product Price", aggregator="avg")
    list_price = fields.Float(string="Sales Price", digits="Product Price", aggregator="avg")
    stock_value = fields.Monetary(string="Stock Value", aggregator="sum")
    sales_value = fields.Monetary(string="Value at Sales Price", aggregator="sum")

    demand_qty = fields.Float(string="Delivered in History", digits="Product Unit",
                              aggregator="sum",
                              help="Quantity delivered to customers or production over the "
                                   "demand history, returns deducted.")
    demand_30 = fields.Float(string="Delivered 30 Days", digits="Product Unit", aggregator="sum")
    returned_qty = fields.Float(string="Returned", digits="Product Unit", aggregator="sum")
    daily_demand = fields.Float(string="Demand per Day", digits=(16, 3), aggregator="sum")
    weekly_mean = fields.Float(string="Demand per Week", digits=(16, 2), aggregator="sum")
    variability = fields.Float(string="Variation (CV)", digits=(16, 2), aggregator="avg",
                               help="Standard deviation of weekly demand divided by its average.")
    trend = fields.Float(string="Trend (%)", digits=(16, 1), aggregator="avg",
                         help="Demand in the recent half of the history compared with the older half.")

    lead_days = fields.Float(string="Lead Time (Days)", digits=(16, 1), aggregator="avg")
    safety_stock = fields.Float(string="Safety Stock", digits="Product Unit", aggregator="sum")
    reorder_point = fields.Float(string="Reorder Point", digits="Product Unit", aggregator="sum")
    order_qty = fields.Float(string="Order Quantity", digits="Product Unit", aggregator="sum",
                             help="Economic order quantity from the order and holding costs in Settings.")
    min_qty = fields.Float(string="Rule Min", digits="Product Unit", aggregator="sum")
    max_qty = fields.Float(string="Rule Max", digits="Product Unit", aggregator="sum")
    rule_count = fields.Integer(string="Reordering Rules", aggregator="sum")
    has_rule = fields.Boolean(string="Has Reordering Rule")
    qty_to_order = fields.Float(string="To Order by Rules", digits="Product Unit", aggregator="sum")
    suggested_qty = fields.Float(string="Suggested Order", digits="Product Unit", aggregator="sum")
    suggested_value = fields.Monetary(string="Value to Order", aggregator="sum")

    days_cover = fields.Float(string="Days of Stock", digits=(16, 1), aggregator="avg")
    stockout_date = fields.Date(string="Runs Out")
    order_by_date = fields.Date(string="Order By")
    last_out_date = fields.Date(string="Last Delivery")
    idle_days = fields.Integer(string="Days Without Delivery", aggregator="max",
                               help="-1 when the product was never delivered.")
    excess_qty = fields.Float(string="Excess Quantity", digits="Product Unit", aggregator="sum")
    excess_value = fields.Monetary(string="Excess Value", aggregator="sum")
    consumption_value = fields.Monetary(string="Delivered Value", aggregator="sum")
    yearly_value = fields.Monetary(string="Delivered Value per Year", aggregator="sum")

    status = fields.Selection(LINE_STATUS, string="Status", index=True)
    status_sequence = fields.Integer(string="Status Order")
    abc = fields.Selection(ABC, string="ABC Class")
    xyz = fields.Selection(XYZ, string="XYZ Class")
    abc_xyz = fields.Char(string="ABC XYZ")
    refreshed_on = fields.Datetime(string="Refreshed On")

    # ------------------------------------------------------------------

    @api.model
    def prisma_refresh(self, company_ids=None):
        """Rebuild the planning lines. Called by the dashboard and the scheduled action."""
        if not self.env.user.has_group("stock.group_stock_user"):
            raise AccessError(self.env._("Only inventory users can refresh the stock planning."))
        companies = self.env["res.company"].browse(company_ids or self.env.companies.ids)
        companies = companies & self.env.user.company_ids
        total = 0
        for company in companies:
            total += self.sudo()._prisma_refresh_company(company.sudo())
        return total

    @api.model
    def _cron_prisma_refresh(self):
        for company in self.env["res.company"].search([]):
            self._prisma_refresh_company(company)

    def _prisma_refresh_company(self, company):
        return engine.refresh_company(
            self.env, company, "prisma_", self._name, "prisma.stock.forecast.snapshot", "",
            self)

    def _prisma_bulk_delete(self, company_id):
        self.env.cr.execute(f'DELETE FROM "{self._table}" WHERE company_id = %s', [company_id])
        self.invalidate_model()

    def _prisma_bulk_create(self, vals_list):
        """Insert many lines in one statement. Lines are figures rebuilt as a whole
        by the engine: no computed fields, no chatter, no per record logic."""
        if not vals_list:
            return
        names = sorted(vals_list[0])
        nullable = []
        for name in names:
            field = self._fields[name]
            assert field.store and not field.compute, name
            nullable.append(field.type != "boolean")
        uid = self.env.uid
        now = fields.Datetime.now()
        tail = [uid, uid, now, now]
        rows = []
        for vals in vals_list:
            row = [None if (value is False and nullable[i]) else value
                   for i, value in enumerate(vals.get(name) for name in names)]
            rows.append(row + tail)
        columns = ", ".join(f'"{name}"' for name in names)
        query = (f'INSERT INTO "{self._table}" ({columns}, create_uid, write_uid, create_date, '
                 f"write_date) VALUES %s")
        execute_values(self.env.cr._obj, query, rows, page_size=1000)
        self.invalidate_model()

    def action_open_forecast(self):
        self.ensure_one()
        warehouses = self.warehouse_id or self.env["stock.warehouse"].search(
            [("company_id", "=", self.company_id.id)])
        return {
            "type": "ir.actions.client",
            "tag": "stock_forecasted",
            "name": self.env._("Forecasted Report"),
            "context": {
                "active_model": "product.product",
                "active_id": self.product_id.id,
                "prisma_warehouse_ids": warehouses.ids,
                "warehouse_id": warehouses[:1].id,
            },
        }

    def action_replenish(self):
        self.ensure_one()
        action = self.env["ir.actions.act_window"]._for_xml_id("stock.action_product_replenish")
        action["context"] = {
            "default_product_id": self.product_id.id,
            "default_product_tmpl_id": self.product_tmpl_id.id,
            "default_quantity": max(self.suggested_qty, 1.0),
            "default_warehouse_id": self.warehouse_id.id or False,
        }
        return action

    def action_open_rules(self):
        self.ensure_one()
        action = self.env["ir.actions.act_window"]._for_xml_id("stock.action_orderpoint")
        domain = [("product_id", "=", self.product_id.id)]
        if self.warehouse_id:
            domain.append(("warehouse_id", "=", self.warehouse_id.id))
        action["domain"] = domain
        action["context"] = {
            "default_product_id": self.product_id.id,
            "default_warehouse_id": self.warehouse_id.id or False,
            "search_default_trigger": False,
        }
        return action

    def action_open_moves(self):
        self.ensure_one()
        action = self.env["ir.actions.act_window"]._for_xml_id("stock.stock_move_action")
        action["domain"] = [("product_id", "=", self.product_id.id),
                            ("state", "not in", ("done", "cancel"))]
        action["context"] = {"search_default_groupby_location_id": False}
        return action


class StockForecastSnapshot(models.Model):
    _name = "prisma.stock.forecast.snapshot"
    _description = "Stock Planning Snapshot"
    _order = "refreshed_on desc"

    company_id = fields.Many2one("res.company", required=True, index=True, ondelete="cascade")
    warehouse_id = fields.Many2one("stock.warehouse", index=True, ondelete="cascade")
    data = fields.Text(string="Weekly Projection")
    line_count = fields.Integer()
    duration = fields.Float(string="Seconds")
    refreshed_on = fields.Datetime()
