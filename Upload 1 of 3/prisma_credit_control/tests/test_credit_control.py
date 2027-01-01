from datetime import timedelta

from odoo import Command, fields
from odoo.exceptions import AccessError, RedirectWarning, UserError
from odoo.tests import Form, tagged

from odoo.addons.sale.tests.common import TestSaleCommon


@tagged("post_install", "-at_install")
class CreditControlCase(TestSaleCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        cls.policy = cls.company.prisma_credit_policy_id
        cls.policy.write({
            "over_limit_action": "hold",
            "overdue_action": "warn",
            "warning_percent": 80,
        })
        cls.Account = cls.env["prisma.credit.account"]
        cls.customer = cls.env["res.partner"].create({"name": "Credit Customer", "is_company": True})
        cls.contact = cls.env["res.partner"].create(
            {"name": "Buyer at Credit Customer", "parent_id": cls.customer.id})
        cls.account = cls.Account._get_for(cls.customer, cls.company)
        cls.account.credit_limit = 1000.0
        cls.product = cls.company_data["product_order_no"]
        cls.salesman = cls.company_data["default_user_salesman"]
        cls.manager = cls.env.user
        cls.manager.group_ids |= cls.env.ref("prisma_credit_control.group_credit_manager")

    def _order(self, amount, partner=None, user=None):
        env = self.env(user=user) if user else self.env
        return env["sale.order"].create({
            "partner_id": (partner or self.customer).id,
            "order_line": [Command.create({
                "product_id": self.product.id,
                "product_uom_qty": 1,
                "price_unit": amount,
                "tax_ids": [Command.clear()],
            })],
        })

    def _posted_invoice(self, amount, days_ago=0, partner=None):
        date = fields.Date.today() - timedelta(days=days_ago)
        move = self.env["account.move"].with_context(prisma_credit_skip=True).create({
            "move_type": "out_invoice",
            "partner_id": (partner or self.customer).id,
            "invoice_date": date,
            "invoice_date_due": date,
            "invoice_line_ids": [Command.create({
                "product_id": self.product.id,
                "price_unit": amount,
                "tax_ids": [Command.clear()],
            })],
        })
        move.with_context(prisma_credit_skip=True).action_post()
        return move


class TestCreditChecks(CreditControlCase):

    def test_01_within_limit_confirms(self):
        order = self._order(500)
        order.action_confirm()
        self.assertEqual(order.state, "sale")
        self.account._refresh()
        self.assertAlmostEqual(self.account.exposure, 500)
        self.assertAlmostEqual(self.account.available, 500)

    def test_02_over_limit_holds_with_request_button(self):
        order = self._order(1500)
        with self.assertRaises(RedirectWarning) as err:
            order.action_confirm()
        self.assertIn("exceeded", str(err.exception.args[0]))
        self.assertEqual(order.state, "draft")

    def test_03_block_stops_salesman_but_manager_can_release(self):
        self.policy.over_limit_action = "block"
        order = self._order(1500, user=self.salesman)
        with self.assertRaises(UserError) as err:
            order.action_confirm()
        self.assertNotIsInstance(err.exception, RedirectWarning)
        # a credit manager gets the release action instead
        with self.assertRaises(RedirectWarning):
            order.with_user(self.manager).action_confirm()

    def test_04_warn_only_confirms_and_logs(self):
        self.policy.over_limit_action = "warn"
        order = self._order(1500)
        order.action_confirm()
        self.assertEqual(order.state, "sale")
        event = self.env["prisma.credit.event"].search([("res_id", "=", order.id),
                                                        ("res_model", "=", "sale.order")])
        self.assertEqual(event.outcome, "warned")

    def test_05_contact_orders_count_on_company(self):
        self._order(700, partner=self.contact).action_confirm()
        with self.assertRaises(RedirectWarning):
            self._order(400).action_confirm()

    def test_06_tolerance(self):
        self.policy.tolerance_percent = 10
        order = self._order(1080)
        order.action_confirm()
        self.assertEqual(order.state, "sale")

    def test_07_request_approve_and_continue(self):
        order = self._order(1500, user=self.salesman)
        wizard_action = order.action_prisma_credit_request()
        wizard = self.env["prisma.credit.request.wizard"].with_user(self.salesman).with_context(
            wizard_action["context"]).create({"note": "Paying Friday"})
        wizard.action_submit()
        request = order.prisma_credit_request_ids
        self.assertEqual(request.state, "pending")
        self.assertEqual(order.prisma_credit_state, "pending")
        # salesman cannot approve his own request
        with self.assertRaises(AccessError):
            request.with_user(self.salesman).action_approve()
        request.with_user(self.manager).action_approve()
        self.assertEqual(order.state, "sale", "approved order is confirmed automatically")
        self.assertEqual(order.prisma_credit_state, "approved")

    def test_08_release_does_not_cover_bigger_order(self):
        order = self._order(1500)
        action = order.action_prisma_credit_request()
        self.company.prisma_credit_auto_continue = False
        wiz = self.env["prisma.credit.request.wizard"].with_context(action["context"]).create({})
        wiz.action_submit()
        order.prisma_credit_request_ids.action_approve()
        order.order_line.price_unit = 3000
        with self.assertRaises(RedirectWarning):
            order.action_confirm()

    def test_09_release_covers_invoice_from_order(self):
        order = self._order(1500)
        action = order.action_prisma_credit_request()
        wiz = self.env["prisma.credit.request.wizard"].with_context(action["context"]).create({})
        wiz.action_approve_now()
        self.assertEqual(order.state, "sale")
        invoice = order._create_invoices()
        invoice.action_post()
        self.assertEqual(invoice.state, "posted")

    def test_10_invoice_posting_check(self):
        move = self.env["account.move"].create({
            "move_type": "out_invoice",
            "partner_id": self.customer.id,
            "invoice_line_ids": [Command.create({
                "product_id": self.product.id, "price_unit": 2000,
                "tax_ids": [Command.clear()]})],
        })
        self.assertEqual(move.prisma_credit_banner_level, "hold")
        with self.assertRaises(RedirectWarning):
            move.action_post()
        self.policy.check_invoice = False
        move.action_post()
        self.assertEqual(move.state, "posted")

    def test_11_overdue_rule(self):
        self.policy.write({"overdue_action": "block", "overdue_days": 5,
                           "overdue_min_amount": 10})
        self._posted_invoice(100, days_ago=3)
        self._order(50).action_confirm()  # within grace period
        self._posted_invoice(100, days_ago=30)
        with self.assertRaises(UserError):
            self._order(50).with_user(self.salesman).action_confirm()
        self.account._refresh()
        self.assertEqual(self.account.status, "overdue")
        self.assertAlmostEqual(self.account.overdue_amount, 100)
        self.assertEqual(self.account.oldest_overdue_days, 30)
        self.assertAlmostEqual(self.account.aged_1_30, 200)

    def test_12_manual_hold_and_exempt(self):
        self.account.write({"on_hold": True, "hold_reason": "Returned cheque"})
        with self.assertRaises(RedirectWarning) as err:
            self._order(10).action_confirm()
        self.assertIn("Returned cheque", str(err.exception.args[0]))
        self.account.exempt = True
        order = self._order(5000)
        order.action_confirm()
        self.assertEqual(order.state, "sale")

    def test_13_no_limit_action(self):
        other = self.env["res.partner"].create({"name": "No Limit Ltd", "is_company": True})
        self._order(10, partner=other).action_confirm()  # default allows
        self.policy.no_limit_action = "hold"
        with self.assertRaises(RedirectWarning):
            self._order(10, partner=other).action_confirm()
        self.policy.default_limit = 500
        self._order(10, partner=other).action_confirm()

    def test_14_tag_policy(self):
        tag = self.env["res.partner.category"].create({"name": "Cash only"})
        cash = self.env["prisma.credit.policy"].create({
            "name": "Cash", "category_ids": [Command.set(tag.ids)],
            "no_limit_action": "block", "over_limit_action": "block"})
        other = self.env["res.partner"].create(
            {"name": "Tagged", "is_company": True, "category_id": [Command.set(tag.ids)]})
        account = self.Account._get_for(other, self.company)
        self.assertEqual(account.effective_policy_id, cash)
        with self.assertRaises(UserError):
            self._order(10, partner=other).with_user(self.salesman).action_confirm()

    def test_15_extension_raises_limit(self):
        self.env["prisma.credit.extension"].create({
            "account_id": self.account.id, "amount": 1000,
            "date_end": fields.Date.today() + timedelta(days=10), "reason": "Season"})
        self.assertAlmostEqual(self.account.effective_limit, 2000)
        self._order(1500).action_confirm()
        ext = self.account.extension_ids
        ext.date_start = fields.Date.today() - timedelta(days=20)
        ext.date_end = fields.Date.today() - timedelta(days=1)
        self.env["prisma.credit.extension"]._expire()
        self.assertEqual(ext.state, "expired")
        self.account._refresh()
        self.assertAlmostEqual(self.account.effective_limit, 1000)

    def test_16_limit_change_through_request(self):
        with self.assertRaises(UserError):
            self.account.with_user(self.salesman).sudo(False).write({"credit_limit": 9999})
        wiz = self.env["prisma.credit.request.wizard"].with_user(self.salesman).with_context(
            self.account.action_request_limit()["context"]).create({"new_limit": 4000})
        wiz.action_submit()
        request = self.account.request_ids.filtered(lambda r: r.request_type == "limit")
        request.action_approve()
        self.assertAlmostEqual(self.account.credit_limit, 4000)
        self.assertAlmostEqual(
            self.customer.with_company(self.company).sudo().credit_limit, 4000,
            "native limit on the contact follows")

    def test_17_native_limit_edit_syncs(self):
        self.customer.with_company(self.company).credit_limit = 3000
        self.assertAlmostEqual(self.account.credit_limit, 3000)

    def test_18_approval_levels(self):
        approver = self.env["res.users"].create({
            "name": "Small approver", "login": "small_approver",
            "group_ids": [Command.set(
                self.env.ref("prisma_credit_control.group_credit_approver").ids)]})
        self.env["prisma.credit.approval.level"].create({
            "name": "Small", "max_amount": 1000, "user_ids": [Command.set(approver.ids)]})
        order = self._order(1200)
        wiz = self.env["prisma.credit.request.wizard"].with_context(
            order.action_prisma_credit_request()["context"]).create({})
        wiz.action_submit()
        request = order.prisma_credit_request_ids
        self.assertEqual(request.approver_ids, approver, "excess 200 goes to the small level")
        self.assertTrue(request.activity_ids)
        request.with_user(approver).action_approve()
        self.assertEqual(order.state, "sale")
        big = self._order(5000)
        wiz = self.env["prisma.credit.request.wizard"].with_context(
            big.action_prisma_credit_request()["context"]).create({})
        wiz.action_submit()
        self.assertNotIn(approver, big.prisma_credit_request_ids.approver_ids)

    def test_19_payment_soft_mode_keeps_quotation(self):
        order = self._order(1500)
        order.with_context(prisma_credit_soft=True).action_confirm()
        self.assertEqual(order.state, "draft")
        self.assertEqual(order.prisma_credit_state, "pending")

    def test_20_auto_release_after_payment(self):
        invoice = self._posted_invoice(900)
        order = self._order(500)
        wiz = self.env["prisma.credit.request.wizard"].with_context(
            order.action_prisma_credit_request()["context"]).create({})
        wiz.action_submit()
        request = order.prisma_credit_request_ids
        self.env["prisma.credit.request"]._recheck_pending(request)
        self.assertEqual(request.state, "pending")
        self.env["account.payment.register"].with_context(
            active_model="account.move", active_ids=invoice.ids).create({})._create_payments()
        self.env["prisma.credit.request"]._recheck_pending(request)
        self.assertEqual(request.state, "approved")
        self.assertTrue(request.auto_decided)
        self.assertEqual(order.state, "sale")

    def test_20b_payment_without_journal_entry(self):
        """Odoo can record a payment without journal entry until the bank statement
        arrives (no outstanding account). The invoice counts as paid."""
        invoice = self._posted_invoice(900, days_ago=40)
        bank = self.env["account.journal"].search([
            ("type", "=", "bank"), ("company_id", "=", self.env.company.id)], limit=1)
        method = bank.inbound_payment_method_line_ids[:1]
        method.payment_account_id = False
        account = self.env["prisma.credit.account"]._get_for(invoice.partner_id, self.env.company)
        account._refresh()
        self.assertGreater(account.overdue_amount, 0)
        payments = self.env["account.payment.register"].with_context(
            active_model="account.move", active_ids=invoice.ids).create(
            {"journal_id": bank.id, "payment_method_line_id": method.id})._create_payments()
        # Community always writes an entry; with Accounting the payment waits for the bank
        self.assertTrue(payments)
        self.assertIn(invoice.payment_state, ("in_payment", "paid"))
        self.assertEqual(account.receivable, 0)
        self.assertEqual(account.overdue_amount, 0)

    def test_21_multi_currency_order(self):
        other_currency = self.setup_other_currency("EUR", rates=[("2000-01-01", 2.0)])
        pricelist = self.env["product.pricelist"].create(
            {"name": "EUR list", "currency_id": other_currency.id})
        order = self._order(1500)
        order.pricelist_id = pricelist
        order.order_line.price_unit = 1500  # 1500 EUR is 750 in company currency
        order.action_confirm()
        self.assertEqual(order.state, "sale")

    def test_22_company_switch_off(self):
        self.company.prisma_credit_enabled = False
        order = self._order(99999)
        order.action_confirm()
        self.assertEqual(order.state, "sale")

    def test_23_reviews_cron(self):
        self.account.next_review_date = fields.Date.today() - timedelta(days=1)
        self.Account._cron_reviews()
        self.assertTrue(self.account.activity_ids)
        self.account.action_mark_reviewed()
        self.assertEqual(self.account.last_review_date, fields.Date.today())
        self.assertGreater(self.account.next_review_date, fields.Date.today())

    def test_24_dashboard_and_cron(self):
        self._order(1500).with_context(prisma_credit_skip=True).action_confirm()
        self.Account._cron_refresh()
        board_action = self.env["prisma.credit.dashboard"].action_open()
        board = self.env["prisma.credit.dashboard"].browse(board_action["res_id"])
        self.assertGreaterEqual(board.over_count, 1)
        self.assertGreater(board.total_exposure, 0)
        for method in ("action_open_all", "action_open_over", "action_open_overdue",
                       "action_open_near", "action_open_hold", "action_open_reviews",
                       "action_open_pending", "action_open_held_orders",
                       "action_open_stopped", "action_open_released",
                       "action_open_extensions", "action_refresh"):
            self.assertTrue(getattr(board, method)())

    def test_25_statement_report(self):
        self._posted_invoice(300, days_ago=40)
        self.account._refresh()
        html = self.env["ir.actions.report"]._render_qweb_html(
            "prisma_credit_control.report_credit_statement", self.account.ids)[0]
        self.assertIn(b"Credit Statement", html)
        self.assertIn(b"31 to 60 days", html)

    def test_26_partner_fields_and_salesman_access(self):
        self._order(800).action_confirm()
        partner = self.customer.with_user(self.salesman)
        self.assertEqual(partner.prisma_credit_status, "warning")
        self.assertAlmostEqual(partner.prisma_credit_available, 200)
        # salesman can read the file but not edit it
        account = self.account.with_user(self.salesman)
        self.assertTrue(account.partner_id)
        with self.assertRaises(AccessError):
            account.write({"exempt": True})

    def test_27_other_company_isolated(self):
        company2 = self.setup_other_company()["company"]
        self.assertTrue(company2.prisma_credit_policy_id, "new companies get a policy")
        acc2 = self.Account._get_for(self.customer, company2)
        self.assertNotEqual(acc2, self.account)
        self.assertEqual(acc2.credit_limit, 0)

    def test_28_policy_names(self):
        company2 = self.setup_other_company()["company"]
        self.assertEqual(company2.prisma_credit_policy_id.name, f"Standard terms, {company2.name}")
        terms = self.env.ref("account.account_payment_term_30days")
        self.env["ir.default"].set("res.partner", "property_payment_term_id", terms.id,
                                   company_id=self.company.id)
        policy = Form(self.env["prisma.credit.policy"])
        self.assertEqual(policy.name, f"{terms.name}, {self.company.name}")
        policy.company_id = company2
        self.assertEqual(policy.name, f"Standard terms, {company2.name}")
        policy.name = "Wholesale"
        policy.company_id = self.company
        self.assertEqual(policy.name, "Wholesale", "a typed name is kept")

    def test_29_dashboard_refresh_rights(self):
        Board = self.env["prisma.credit.dashboard"]
        self.assertTrue(Board.with_user(self.salesman).js_refresh())
        plain = self.env["res.users"].create({
            "name": "No credit", "login": "no_credit_user",
            "group_ids": [(6, 0, [self.env.ref("base.group_user").id])]})
        with self.assertRaises(AccessError):
            Board.with_user(plain).js_refresh()
