from collections import defaultdict
from datetime import timedelta

from odoo import api, fields, models
from odoo.exceptions import AccessError

from . import forecast_engine as engine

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

    def _prisma_refresh_forecast(self):
        """Recompute the forecast columns of the Replenishment screen."""
        by_company = defaultdict(list)
        for op in self.sudo().filtered(lambda o: o.product_id and o.warehouse_id):
            by_company[op.company_id].append(op.id)
        for company, ids in by_company.items():
            engine.refresh_orderpoints(self.sudo().env, company, "prisma_", ids)
        return True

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
        # planning lines and the Replenishment columns in one pass per company
        self.env["prisma.stock.forecast.line"]._cron_prisma_refresh()

    def _get_orderpoint_action(self):
        action = super()._get_orderpoint_action()
        company = self.env.company
        if company.prisma_forecast_refresh_on_open:
            # skip when the figures are recent, opening the screen stays quick
            recent = fields.Datetime.now() - timedelta(minutes=15)
            stale = self.search([("trigger", "=", "manual"), ("company_id", "=", company.id),
                                 "|", ("prisma_refreshed_on", "=", False),
                                 ("prisma_refreshed_on", "<", recent)])
            if stale:
                stale._prisma_refresh_forecast()
                stale.sudo().write({"prisma_refreshed_on": fields.Datetime.now()})
        return action
