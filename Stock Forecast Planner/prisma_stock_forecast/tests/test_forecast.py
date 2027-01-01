from datetime import timedelta

from odoo import fields
from odoo.exceptions import AccessError
from odoo.tests import tagged
from odoo.tests.common import TransactionCase, new_test_user


@tagged("post_install", "-at_install")
class TestStockForecastPlanner(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        cls.warehouse = cls.env["stock.warehouse"].search([("company_id", "=", cls.company.id)], limit=1)
        cls.stock = cls.warehouse.lot_stock_id
        cls.customers = cls.env.ref("stock.stock_location_customers")
        cls.suppliers = cls.env.ref("stock.stock_location_suppliers")
        cls.vendor = cls.env["res.partner"].create({"name": "Forecast Vendor"})
        cls.product = cls.env["product.product"].create({
            "name": "Forecast Widget", "is_storable": True, "standard_price": 4.0,
            "seller_ids": [(0, 0, {"partner_id": cls.vendor.id, "price": 3.0})],
        })
        cls.company.write({
            "prisma_forecast_history_days": 30, "prisma_forecast_soon_days": 5,
            "prisma_forecast_overstock_days": 120,
        })

    def _ship(self, qty, days_ago):
        move = self.env["stock.move"].create({
            "product_id": self.product.id, "product_uom_qty": qty,
            "location_id": self.stock.id, "location_dest_id": self.customers.id,
        })
        move._action_confirm()
        move._action_assign()
        move.quantity = qty
        move.picked = True
        move._action_done()
        move.date = fields.Datetime.now() - timedelta(days=days_ago)
        return move

    def _planned(self, qty, days, incoming):
        src, dst = (self.suppliers, self.stock) if incoming else (self.stock, self.customers)
        move = self.env["stock.move"].create({
            "product_id": self.product.id, "product_uom_qty": qty,
            "location_id": src.id, "location_dest_id": dst.id,
            "date": fields.Datetime.now() + timedelta(days=days),
        })
        move._action_confirm()
        move.date = fields.Datetime.now() + timedelta(days=days)
        return move

    def _rule(self, **vals):
        return self.env["stock.warehouse.orderpoint"].create({
            "product_id": self.product.id, "warehouse_id": self.warehouse.id,
            "location_id": self.stock.id, "trigger": "manual", **vals,
        })

    def test_demand_and_days_of_stock(self):
        self.env["stock.quant"]._update_available_quantity(self.product, self.stock, 400)  # 100 left
        for day in range(30):
            self._ship(10, day)
        rule = self._rule(product_min_qty=0, product_max_qty=0)
        rule._prisma_refresh_forecast()
        self.assertAlmostEqual(rule.prisma_daily_demand, 10.0)
        self.assertAlmostEqual(rule.prisma_demand_30, 300.0)
        self.assertAlmostEqual(rule.prisma_days_cover, 10.0)
        self.assertEqual(rule.prisma_stockout_date, fields.Date.context_today(rule) + timedelta(days=10))
        self.assertEqual(rule.prisma_vendor_id, self.vendor)
        self.assertEqual(rule.prisma_status, "ok")

    def test_returns_reduce_demand(self):
        self.env["stock.quant"]._update_available_quantity(self.product, self.stock, 100)
        self._ship(30, 3)
        back = self.env["stock.move"].create({
            "product_id": self.product.id, "product_uom_qty": 15,
            "location_id": self.customers.id, "location_dest_id": self.stock.id,
        })
        back._action_confirm()
        back.quantity = 15
        back.picked = True
        back._action_done()
        rule = self._rule()
        rule._prisma_refresh_forecast()
        self.assertAlmostEqual(rule.prisma_daily_demand, 0.5)

    def test_critical_when_planned_deliveries_exceed_stock(self):
        self.env["stock.quant"]._update_available_quantity(self.product, self.stock, 10)
        self._planned(25, 4, incoming=False)
        rule = self._rule()
        rule._prisma_refresh_forecast()
        self.assertEqual(rule.prisma_status, "critical")
        self.assertEqual(rule.prisma_stockout_date, fields.Date.context_today(rule) + timedelta(days=4))

    def test_order_status_and_value(self):
        self.env["stock.quant"]._update_available_quantity(self.product, self.stock, 5)
        rule = self._rule(product_min_qty=10, product_max_qty=40)
        rule._prisma_refresh_forecast()
        self.assertGreater(rule.qty_to_order, 0)
        self.assertEqual(rule.prisma_status, "order")
        self.assertAlmostEqual(rule.prisma_order_value, rule.qty_to_order * 3.0)

    def test_soon_and_overstock(self):
        self.env["stock.quant"]._update_available_quantity(self.product, self.stock, 180)
        for day in range(30):
            self._ship(5, day)  # 30 left, 5 a day
        self.company.prisma_forecast_soon_days = 10
        rule = self._rule()
        rule._prisma_refresh_forecast()
        self.assertAlmostEqual(rule.prisma_days_cover, 6.0)
        self.assertEqual(rule.prisma_status, "soon")  # 6 days left, less than lead time plus 10 days
        self.env["stock.quant"]._update_available_quantity(self.product, self.stock, 2000)
        rule._prisma_refresh_forecast()
        self.assertEqual(rule.prisma_status, "overstock")
        self.company.prisma_forecast_overstock_days = 0
        rule._prisma_refresh_forecast()
        self.assertEqual(rule.prisma_status, "ok")

    def test_no_demand_and_late_receipts(self):
        self.env["stock.quant"]._update_available_quantity(self.product, self.stock, 3)
        receipt = self._planned(10, 2, incoming=True)
        receipt.date = fields.Datetime.now() - timedelta(days=2)
        rule = self._rule()
        rule._prisma_refresh_forecast()
        self.assertEqual(rule.prisma_status, "nodemand")
        self.assertEqual(rule.prisma_days_cover, 9999.0)
        self.assertEqual(rule.prisma_late_receipts, 1)
        self.assertFalse(rule.prisma_stockout_date)

    def test_drafts_follow_setting(self):
        self.env["stock.quant"]._update_available_quantity(self.product, self.stock, 5)
        draft = self.env["stock.move"].create({
            "product_id": self.product.id, "product_uom_qty": 20,
            "location_id": self.stock.id, "location_dest_id": self.customers.id,
            "date": fields.Datetime.now() + timedelta(days=3),
        })
        self.assertEqual(draft.state, "draft")
        rule = self._rule()
        self.company.prisma_forecast_include_draft = True
        rule._prisma_refresh_forecast()
        self.assertTrue(rule.prisma_stockout_date)
        self.company.prisma_forecast_include_draft = False
        rule._prisma_refresh_forecast()
        self.assertFalse(rule.prisma_stockout_date)

    def test_refresh_rights(self):
        rule = self._rule()
        user = new_test_user(self.env, login="fc_stock_user", groups="stock.group_stock_user")
        model = self.env["stock.warehouse.orderpoint"].with_user(user)
        self.assertTrue(model.prisma_refresh_forecast(ids=rule.ids))
        portal = new_test_user(self.env, login="fc_sales_only", groups="base.group_user")
        with self.assertRaises(AccessError):
            self.env["stock.warehouse.orderpoint"].with_user(portal).prisma_refresh_forecast(ids=rule.ids)

    def test_vendor_currency_and_unit(self):
        eur = self.env.ref("base.EUR")
        eur.active = True
        dozen = self.env.ref("uom.product_uom_dozen")
        product = self.env["product.product"].create({
            "name": "Forecast Dozen", "is_storable": True,
            "seller_ids": [(0, 0, {"partner_id": self.vendor.id, "price": 120.0,
                                   "currency_id": eur.id, "uom_id": dozen.id})],
        })
        rule = self.env["stock.warehouse.orderpoint"].create({
            "product_id": product.id, "warehouse_id": self.warehouse.id, "location_id": self.stock.id,
            "trigger": "manual", "product_min_qty": 10, "product_max_qty": 20,
        })
        rule._prisma_refresh_forecast()
        expected = eur._convert(10.0, self.company.currency_id, self.company,
                                fields.Date.context_today(rule), round=False)
        self.assertAlmostEqual(rule.prisma_unit_cost, expected, places=2)
        self.assertAlmostEqual(rule.prisma_order_value, expected * rule.qty_to_order, places=1)

    def test_cron_and_settings(self):
        rule = self._rule()
        self.env["stock.warehouse.orderpoint"]._cron_prisma_refresh_forecast()
        self.assertTrue(rule.prisma_refreshed_on)
        settings = self.env["res.config.settings"].create({
            "prisma_forecast_range": "180", "prisma_forecast_new_screen": False,
        })
        settings.execute()
        self.assertEqual(self.company.prisma_forecast_range, "180")
        self.assertFalse(self.company.prisma_forecast_new_screen)
        cron = self.env.ref("prisma_stock_forecast.cron_forecast_refresh")
        self.assertTrue(cron.active)

    def test_planning_settings_and_dashboard(self):
        company = self.company
        self.assertEqual(company.prisma_forecast_service_level, 95.0)
        self.assertEqual(company.prisma_forecast_dead_days, 90)
        settings = self.env["res.config.settings"].create({
            "prisma_forecast_service_level": 99.0, "prisma_forecast_abc_a": 70.0,
            "prisma_forecast_order_cost": 80.0,
        })
        settings.execute()
        self.assertEqual(company.prisma_forecast_service_level, 99.0)
        self.assertEqual(company.prisma_forecast_abc_a, 70.0)
        action = self.env.ref("prisma_stock_forecast.action_stock_forecast_dashboard")
        self.assertEqual(action.tag, "prisma_stock_forecast_dashboard")
        menu = self.env.ref("prisma_stock_forecast.menu_stock_forecast_dashboard")
        self.assertEqual(menu.parent_id, self.env.ref("stock.menu_warehouse_report"))


    # ------------------------------------------------------------------
    # planning lines behind the dashboard

    def _lines(self, **domain):
        Line = self.env["prisma.stock.forecast.line"]
        Line.prisma_refresh(company_ids=self.company.ids)
        base = [("product_id", "=", self.product.id)]
        for key, value in domain.items():
            base.append((key, "=", value))
        return Line.search(base)

    def test_planning_line_figures(self):
        self.env["stock.quant"]._update_available_quantity(self.product, self.stock, 400)
        for day in range(30):
            self._ship(10, day)
        self._planned(50, 5, incoming=True)
        self._planned(20, 3, incoming=False)
        line = self._lines(warehouse_id=False)
        self.assertEqual(len(line), 1)
        self.assertAlmostEqual(line.on_hand, 100.0)
        self.assertAlmostEqual(line.incoming, 50.0)
        self.assertAlmostEqual(line.outgoing, 20.0)
        self.assertAlmostEqual(line.forecast, 130.0)
        self.assertAlmostEqual(line.daily_demand, 10.0)
        self.assertAlmostEqual(line.demand_30, 300.0)
        self.assertAlmostEqual(line.days_cover, 13.0)
        self.assertAlmostEqual(line.stock_value, 400.0)
        self.assertEqual(line.vendor_id, self.vendor)
        self.assertAlmostEqual(line.suggested_value, line.suggested_qty * 3.0)
        self.assertEqual(line.abc, "A")
        self.assertEqual(line.xyz, "X")
        self.assertTrue(line.refreshed_on)
        snapshot = self.env["prisma.stock.forecast.snapshot"].search(
            [("company_id", "=", self.company.id), ("warehouse_id", "=", False)])
        self.assertEqual(len(snapshot), 1)
        self.assertIn('"value"', snapshot.data)

    def test_statuses(self):
        # out of stock with demand
        for day in range(10):
            self._ship(1, day + 1)
        self.assertEqual(self._lines(warehouse_id=False).status, "out")
        # dead stock: in stock, never delivered
        other = self.env["product.product"].create({"name": "Forecast Shelf Warmer", "is_storable": True,
                                                    "standard_price": 2.0})
        self.env["stock.quant"]._update_available_quantity(other, self.stock, 7)
        self.env["prisma.stock.forecast.line"].prisma_refresh(company_ids=self.company.ids)
        line = self.env["prisma.stock.forecast.line"].search(
            [("product_id", "=", other.id), ("warehouse_id", "=", False)])
        self.assertEqual(line.status, "dead")
        self.assertAlmostEqual(line.excess_value, 14.0)

    def test_two_warehouses(self):
        second = self.env["stock.warehouse"].create({"name": "Forecast Second", "code": "FC2"})
        self.env["stock.quant"]._update_available_quantity(self.product, self.stock, 30)
        self.env["stock.quant"]._update_available_quantity(self.product, second.lot_stock_id, 12)
        # a transfer between the two warehouses: out of one, into the other, not for the company
        move = self.env["stock.move"].create({
            "product_id": self.product.id, "product_uom_qty": 5,
            "location_id": self.stock.id, "location_dest_id": second.lot_stock_id.id,
        })
        move._action_confirm()
        first_line = self._lines(warehouse_id=self.warehouse.id)
        second_line = self.env["prisma.stock.forecast.line"].search(
            [("product_id", "=", self.product.id), ("warehouse_id", "=", second.id)])
        total = self.env["prisma.stock.forecast.line"].search(
            [("product_id", "=", self.product.id), ("warehouse_id", "=", False)])
        self.assertAlmostEqual(first_line.on_hand, 30.0)
        self.assertAlmostEqual(first_line.outgoing, 5.0)
        self.assertAlmostEqual(second_line.on_hand, 12.0)
        self.assertAlmostEqual(second_line.incoming, 5.0)
        self.assertAlmostEqual(total.on_hand, 42.0)
        self.assertAlmostEqual(total.incoming, 0.0)
        self.assertAlmostEqual(total.outgoing, 0.0)
        # same figures as Odoo for each warehouse and for both
        product = self.product.with_context(warehouse_id=second.id)
        self.assertAlmostEqual(second_line.forecast, product.virtual_available)
        self.assertAlmostEqual(total.forecast, self.product.with_context(
            warehouse_id=[self.warehouse.id, second.id]).virtual_available)

    def test_single_warehouse_keeps_company_lines_only(self):
        self.env["stock.quant"]._update_available_quantity(self.product, self.stock, 3)
        if self.env["stock.warehouse"].search_count([("company_id", "=", self.company.id)]) == 1:
            self.assertFalse(self._lines(warehouse_id=self.warehouse.id))
            self.assertTrue(self.env["prisma.stock.forecast.line"].search(
                [("product_id", "=", self.product.id), ("warehouse_id", "=", False)]))

    def test_refresh_is_repeatable(self):
        self.env["stock.quant"]._update_available_quantity(self.product, self.stock, 3)
        Line = self.env["prisma.stock.forecast.line"]
        Line.prisma_refresh(company_ids=self.company.ids)
        first = Line.search_count([("company_id", "=", self.company.id)])
        Line.prisma_refresh(company_ids=self.company.ids)
        self.assertEqual(Line.search_count([("company_id", "=", self.company.id)]), first)

    def test_planning_rights(self):
        user = new_test_user(self.env, login="fc_planner", groups="stock.group_stock_user")
        self.assertGreaterEqual(self.env["prisma.stock.forecast.line"].with_user(user).prisma_refresh(), 0)
        outsider = new_test_user(self.env, login="fc_outsider", groups="base.group_user")
        with self.assertRaises(AccessError):
            self.env["prisma.stock.forecast.line"].with_user(outsider).prisma_refresh()
        with self.assertRaises(AccessError):
            self.env["prisma.stock.forecast.line"].with_user(user).create({
                "company_id": self.company.id, "product_id": self.product.id})

    def test_line_actions(self):
        self.env["stock.quant"]._update_available_quantity(self.product, self.stock, 3)
        line = self._lines(warehouse_id=False)
        action = line.action_open_forecast()
        self.assertEqual(action["tag"], "stock_forecasted")
        self.assertEqual(action["context"]["active_id"], self.product.id)
        self.assertEqual(line.action_replenish()["res_model"], "product.replenish")
        self.assertEqual(line.action_open_rules()["res_model"], "stock.warehouse.orderpoint")
        self.assertEqual(line.action_open_moves()["res_model"], "stock.move")
