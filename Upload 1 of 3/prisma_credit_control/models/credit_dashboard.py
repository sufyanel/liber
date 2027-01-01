from datetime import timedelta

from odoo import api, fields, models
from odoo.exceptions import AccessError


class PrismaCreditDashboard(models.Model):
    _name = "prisma.credit.dashboard"
    _description = "Credit Dashboard"

    name = fields.Char(default="Credit Dashboard")
    company_id = fields.Many2one(
        "res.company", required=True, default=lambda self: self.env.company, index=True)
    currency_id = fields.Many2one(related="company_id.currency_id")

    total_exposure = fields.Monetary(compute="_compute_figures")
    total_limit = fields.Monetary(compute="_compute_figures")
    total_overdue = fields.Monetary(compute="_compute_figures")
    usage_percent = fields.Float(compute="_compute_figures")
    customer_count = fields.Integer(compute="_compute_figures")
    over_count = fields.Integer(compute="_compute_figures")
    overdue_count = fields.Integer(compute="_compute_figures")
    near_count = fields.Integer(compute="_compute_figures")
    hold_count = fields.Integer(compute="_compute_figures")
    pending_count = fields.Integer(compute="_compute_figures")
    pending_amount = fields.Monetary(compute="_compute_figures")
    held_order_count = fields.Integer(compute="_compute_figures")
    stopped_30_count = fields.Integer(compute="_compute_figures")
    released_30_count = fields.Integer(compute="_compute_figures")
    review_due_count = fields.Integer(compute="_compute_figures")
    extension_count = fields.Integer(compute="_compute_figures")
    aged_current = fields.Monetary(compute="_compute_figures")
    aged_1_30 = fields.Monetary(compute="_compute_figures")
    aged_31_60 = fields.Monetary(compute="_compute_figures")
    aged_61_90 = fields.Monetary(compute="_compute_figures")
    aged_90 = fields.Monetary(compute="_compute_figures")
    top_account_ids = fields.Many2many(
        "prisma.credit.account", compute="_compute_figures", string="Largest Exposure")
    attention_account_ids = fields.Many2many(
        "prisma.credit.account", compute="_compute_figures", string="Needs Attention")
    pending_request_ids = fields.Many2many(
        "prisma.credit.request", compute="_compute_figures", string="Waiting for Approval")
    refreshed_on = fields.Datetime(compute="_compute_figures")

    @api.depends_context("uid", "company")
    def _compute_figures(self):
        Account = self.env["prisma.credit.account"]
        Request = self.env["prisma.credit.request"]
        Event = self.env["prisma.credit.event"]
        since = fields.Datetime.now() - timedelta(days=30)
        today = fields.Date.context_today(self)
        for board in self:
            company_domain = [("company_id", "=", board.company_id.id)]
            accounts = Account.search(company_domain + [("active", "=", True)])
            pending = Request.search(company_domain + [("state", "=", "pending")])
            board.total_exposure = sum(accounts.mapped("exposure"))
            board.total_limit = sum(accounts.mapped("effective_limit"))
            board.total_overdue = sum(accounts.mapped("overdue_amount"))
            limited = accounts.filtered("effective_limit")
            used = sum(limited.mapped("exposure"))
            board.usage_percent = (used / board.total_limit * 100.0) if board.total_limit else 0.0
            board.customer_count = len(accounts)
            board.over_count = len(accounts.filtered(lambda a: a.status == "over"))
            board.overdue_count = len(accounts.filtered(lambda a: a.overdue_amount > 0))
            board.near_count = len(accounts.filtered(lambda a: a.status == "warning"))
            board.hold_count = len(accounts.filtered("on_hold"))
            board.pending_count = len(pending)
            board.pending_amount = sum(pending.mapped("amount"))
            board.held_order_count = len(pending.filtered("sale_order_id"))
            board.stopped_30_count = Event.search_count(
                company_domain + [("outcome", "in", ("held", "blocked")),
                                  ("create_date", ">=", since)])
            board.released_30_count = Event.search_count(
                company_domain + [("outcome", "=", "released"), ("create_date", ">=", since)])
            board.review_due_count = len(accounts.filtered(
                lambda a: a.next_review_date and a.next_review_date <= today))
            board.extension_count = self.env["prisma.credit.extension"].search_count(
                company_domain + [("state", "=", "approved")])
            for field in ("aged_current", "aged_1_30", "aged_31_60", "aged_61_90", "aged_90"):
                board[field] = sum(accounts.mapped(field))
            board.top_account_ids = accounts.sorted("exposure", reverse=True)[:10]
            board.attention_account_ids = accounts.filtered(
                lambda a: a.status in ("over", "overdue", "hold"))\
                .sorted("exposure", reverse=True)[:10]
            board.pending_request_ids = pending[:10]
            dates = [d for d in accounts.mapped("refreshed_on") if d]
            board.refreshed_on = min(dates) if dates else False

    @api.model
    def action_open(self):
        board = self.search([("company_id", "=", self.env.company.id)], limit=1)
        if not board:
            board = self.sudo().create({"company_id": self.env.company.id})
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Credit Dashboard"),
            "res_model": self._name,
            "res_id": board.id,
            "view_mode": "form",
            "views": [(self.env.ref("prisma_credit_control.view_credit_dashboard_form").id,
                       "form")],
            "target": "current",
            "context": {"form_view_initial_mode": "readonly"},
        }

    @api.model
    def js_refresh(self):
        """Called by the dashboard: recalculate every credit file of the current company."""
        if not self.env.user.has_group("prisma_credit_control.group_credit_user"):
            raise AccessError(self.env._("Only credit users can refresh the figures."))
        company = self.env.company
        Account = self.env["prisma.credit.account"].sudo()
        Account._sync_all_accounts(company)
        Account.search([("company_id", "=", company.id)])._refresh()
        return True

    def action_refresh(self):
        accounts = self.env["prisma.credit.account"].search(
            [("company_id", "in", self.company_id.ids)])
        self.env["prisma.credit.account"].sudo()._sync_all_accounts(self.company_id)
        accounts.sudo()._refresh()
        return self.action_open()

    def _open_accounts(self, domain, name):
        action = self.env["ir.actions.act_window"]._for_xml_id(
            "prisma_credit_control.action_credit_account")
        action["domain"] = [("company_id", "=", self.company_id.id)] + domain
        action["name"] = name
        return action

    def action_open_all(self):
        return self._open_accounts([], self.env._("Credit Files"))

    def action_open_over(self):
        return self._open_accounts([("status", "=", "over")], self.env._("Over Limit"))

    def action_open_overdue(self):
        return self._open_accounts([("overdue_amount", ">", 0)], self.env._("Overdue"))

    def action_open_near(self):
        return self._open_accounts([("status", "=", "warning")], self.env._("Close to Limit"))

    def action_open_hold(self):
        return self._open_accounts([("on_hold", "=", True)], self.env._("On Hold"))

    def action_open_reviews(self):
        return self._open_accounts(
            [("next_review_date", "<=", fields.Date.context_today(self))],
            self.env._("Reviews Due"))

    def action_open_pending(self):
        action = self.env["ir.actions.act_window"]._for_xml_id(
            "prisma_credit_control.action_credit_request")
        action["domain"] = [("company_id", "=", self.company_id.id), ("state", "=", "pending")]
        return action

    def action_open_held_orders(self):
        orders = self.env["prisma.credit.request"].search([
            ("company_id", "=", self.company_id.id), ("state", "=", "pending"),
            ("sale_order_id", "!=", False)]).sale_order_id
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Orders Waiting for Credit Approval"),
            "res_model": "sale.order",
            "view_mode": "list,form",
            "domain": [("id", "in", orders.ids)],
        }

    def _open_events(self, outcomes, name):
        action = self.env["ir.actions.act_window"]._for_xml_id(
            "prisma_credit_control.action_credit_event")
        action["domain"] = [
            ("company_id", "=", self.company_id.id), ("outcome", "in", outcomes),
            ("create_date", ">=", fields.Datetime.now() - timedelta(days=30))]
        action["name"] = name
        return action

    def action_open_stopped(self):
        return self._open_events(["held", "blocked"], self.env._("Stopped in the Last 30 Days"))

    def action_open_released(self):
        return self._open_events(["released"], self.env._("Released in the Last 30 Days"))

    def action_open_extensions(self):
        action = self.env["ir.actions.act_window"]._for_xml_id(
            "prisma_credit_control.action_credit_extension")
        action["domain"] = [("company_id", "=", self.company_id.id), ("state", "=", "approved")]
        return action
