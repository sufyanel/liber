from dateutil.relativedelta import relativedelta

from odoo import api, fields, models
from odoo.exceptions import UserError

from ..models.credit_account import CHECKPOINTS


class PrismaCreditRequestWizard(models.TransientModel):
    _name = "prisma.credit.request.wizard"
    _description = "Ask for Credit Approval"

    account_id = fields.Many2one("prisma.credit.account", required=True, readonly=True)
    partner_id = fields.Many2one(related="account_id.partner_id")
    currency_id = fields.Many2one(related="account_id.currency_id")
    current_limit = fields.Monetary(related="account_id.credit_limit", string="Current Limit")
    exposure = fields.Monetary(related="account_id.exposure")
    request_type = fields.Selection(
        [("release", "Release this document"), ("limit", "Change the limit"),
         ("extension", "Temporary increase")],
        required=True, default="release")
    checkpoint = fields.Selection(CHECKPOINTS)
    res_model = fields.Char()
    res_id = fields.Integer()
    amount = fields.Monetary(string="Document Amount", readonly=True)
    check_message = fields.Text(string="Why It Stopped", readonly=True)
    new_limit = fields.Monetary()
    extension_amount = fields.Monetary(string="Increase")
    extension_end = fields.Date(
        string="Until", default=lambda self: fields.Date.context_today(self)
        + relativedelta(months=1))
    note = fields.Text(string="Reason")
    is_manager = fields.Boolean(compute="_compute_is_manager")
    can_self_approve = fields.Boolean(compute="_compute_is_manager")

    @api.depends_context("uid")
    @api.depends("account_id")
    def _compute_is_manager(self):
        manager = self.env.user.has_group("prisma_credit_control.group_credit_manager")
        for wizard in self:
            wizard.is_manager = manager
            wizard.can_self_approve = manager and \
                wizard.account_id.company_id.prisma_credit_manager_self_approve

    def _document(self):
        if self.res_model and self.res_id and self.res_model in self.env:
            return self.env[self.res_model].browse(self.res_id).exists()
        return None

    def _prepare_request(self):
        self.ensure_one()
        account = self.account_id
        if self.request_type == "limit" and self.new_limit < 0:
            raise UserError(self.env._("The new limit cannot be negative."))
        if self.request_type == "extension" and (
                self.extension_amount <= 0 or not self.extension_end):
            raise UserError(self.env._("Give the increase and the date it ends."))
        doc = self._document() if self.request_type == "release" else None
        projected = account.exposure + (self.amount or 0.0)
        limit = account.effective_limit
        return {
            "account_id": account.id,
            "request_type": self.request_type,
            "checkpoint": self.checkpoint if doc else False,
            "res_model": doc._name if doc else False,
            "res_id": doc.id if doc else False,
            "document_name": doc.display_name if doc else False,
            "amount": self.amount if doc else 0.0,
            "exposure": account.exposure,
            "credit_limit": limit,
            "excess": max(projected - limit, 0.0) if limit else projected,
            "check_message": self.check_message,
            "new_limit": self.new_limit,
            "extension_amount": self.extension_amount,
            "extension_end": self.extension_end,
            "note": self.note,
        }

    def _create_request(self):
        self.ensure_one()
        doc = self._document() if self.request_type == "release" else None
        Request = self.env["prisma.credit.request"]
        if doc:
            pending = Request.search([
                ("res_model", "=", doc._name), ("res_id", "=", doc.id),
                ("state", "=", "pending")], limit=1)
            if pending:
                if self.note:
                    pending.message_post(body=self.note)
                return pending
        return Request.create(self._prepare_request())

    def action_submit(self):
        request = self._create_request()
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "title": self.env._("Sent for approval"),
                "message": self.env._(
                    "%(name)s is waiting for %(people)s.", name=request.name,
                    people=", ".join(request.approver_ids.mapped("name")) or
                    self.env._("a credit manager")),
                "type": "info",
                "next": {"type": "ir.actions.client", "tag": "soft_reload"},
            },
        }

    def action_approve_now(self):
        if not self.can_self_approve:
            raise UserError(self.env._("Only a credit manager can approve on the spot."))
        request = self._create_request()
        request.action_approve()
        doc = self._document()
        if doc:
            return {
                "type": "ir.actions.act_window",
                "res_model": doc._name,
                "res_id": doc.id,
                "view_mode": "form",
                "views": [(False, "form")],
                "target": "main",
            }
        return {"type": "ir.actions.act_window_close"}
