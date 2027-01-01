import logging

from dateutil.relativedelta import relativedelta

from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError

from .credit_account import CHECKPOINTS

_logger = logging.getLogger(__name__)


class PrismaCreditRequest(models.Model):
    _name = "prisma.credit.request"
    _description = "Credit Approval Request"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _order = "state_sequence, create_date desc, id desc"
    _mail_post_access = "read"

    name = fields.Char(readonly=True, default="/", copy=False)
    account_id = fields.Many2one(
        "prisma.credit.account", string="Credit File", required=True, index=True,
        ondelete="cascade")
    partner_id = fields.Many2one(related="account_id.partner_id", store=True)
    company_id = fields.Many2one(related="account_id.company_id", store=True)
    currency_id = fields.Many2one(related="account_id.currency_id")
    request_type = fields.Selection(
        [("release", "Release a document"), ("limit", "Change the limit"),
         ("extension", "Temporary increase")],
        required=True, default="release", string="Request")
    checkpoint = fields.Selection(CHECKPOINTS)

    res_model = fields.Char(string="Document Model", readonly=True)
    res_id = fields.Many2oneReference(model_field="res_model", readonly=True)
    document_name = fields.Char(string="Document", readonly=True)
    sale_order_id = fields.Many2one("sale.order", readonly=True, index=True)
    move_id = fields.Many2one("account.move", string="Invoice", readonly=True, index=True)

    amount = fields.Monetary(string="Document Amount", readonly=True)
    exposure = fields.Monetary(readonly=True)
    credit_limit = fields.Monetary(string="Limit at Request", readonly=True)
    excess = fields.Monetary(string="Amount Over Limit", readonly=True)
    check_message = fields.Text(string="Check Result", readonly=True)

    new_limit = fields.Monetary(string="New Limit")
    extension_amount = fields.Monetary(string="Increase")
    extension_end = fields.Date(string="Increase Until")

    note = fields.Text(string="Reason for Request")
    requested_by_id = fields.Many2one(
        "res.users", default=lambda self: self.env.user, readonly=True)
    approver_ids = fields.Many2many(
        "res.users", "prisma_credit_request_approver_rel", "request_id", "user_id",
        string="Approvers", readonly=True)
    can_decide = fields.Boolean(compute="_compute_can_decide")
    state = fields.Selection(
        [("pending", "Waiting"), ("approved", "Approved"), ("rejected", "Rejected"),
         ("cancelled", "Cancelled")],
        default="pending", required=True, tracking=True, index=True)
    state_sequence = fields.Integer(compute="_compute_state_sequence", store=True)
    decided_by_id = fields.Many2one("res.users", readonly=True, tracking=True)
    decided_on = fields.Datetime(readonly=True)
    decision_note = fields.Text(tracking=True)
    auto_decided = fields.Boolean(readonly=True)

    @api.depends("state")
    def _compute_state_sequence(self):
        order = {"pending": 1, "approved": 2, "rejected": 3, "cancelled": 4}
        for request in self:
            request.state_sequence = order.get(request.state, 9)

    @api.depends_context("uid")
    @api.depends("approver_ids", "state")
    def _compute_can_decide(self):
        manager = self.env.user.has_group("prisma_credit_control.group_credit_manager")
        for request in self:
            request.can_decide = request.state == "pending" and (
                manager or self.env.user in request.approver_ids)

    @api.depends("name", "partner_id", "document_name")
    def _compute_display_name(self):
        for request in self:
            parts = [request.name or "", request.partner_id.name or ""]
            if request.document_name:
                parts.append(request.document_name)
            request.display_name = " · ".join(p for p in parts if p)

    # ------------------------------------------------------------------

    @api.model_create_multi
    def create(self, vals_list):
        Level = self.env["prisma.credit.approval.level"].sudo()
        for vals in vals_list:
            if vals.get("name", "/") == "/":
                vals["name"] = self.env["ir.sequence"].next_by_code(
                    "prisma.credit.request") or "/"
            model = vals.get("res_model")
            if model == "sale.order":
                vals["sale_order_id"] = vals.get("res_id")
            elif model == "account.move":
                vals["move_id"] = vals.get("res_id")
        requests = super().create(vals_list)
        for request in requests:
            if not request.approver_ids:
                size = request._size_for_approval()
                request.sudo().approver_ids = Level._approvers_for(
                    request.company_id, size, request.request_type)
            request._notify_approvers()
            request._notify_customer()
        return requests

    def _size_for_approval(self):
        self.ensure_one()
        if self.request_type == "limit":
            return max(self.new_limit - self.account_id.credit_limit, 0.0)
        if self.request_type == "extension":
            return self.extension_amount
        return self.excess or self.amount

    def _document(self):
        self.ensure_one()
        if self.res_model and self.res_id and self.res_model in self.env:
            return self.env[self.res_model].browse(self.res_id).exists()
        return None

    def _notify_approvers(self):
        self.ensure_one()
        if not self.company_id.prisma_credit_notify_approvers:
            return
        summary = self.env._("Credit approval: %(name)s", name=self.partner_id.name)
        for user in self.approver_ids:
            self.sudo().activity_schedule(
                "prisma_credit_control.activity_credit_approval",
                user_id=user.id, summary=summary, note=self.note or self.check_message or "")
        partners = self.approver_ids.partner_id
        if partners:
            self.sudo().message_subscribe(partner_ids=partners.ids)

    def _notify_customer(self):
        self.ensure_one()
        if not (self.company_id.prisma_credit_notify_customer and self.sale_order_id):
            return
        template = self.company_id.prisma_credit_customer_template_id or self.env.ref(
            "prisma_credit_control.mail_template_order_on_hold", raise_if_not_found=False)
        if template:
            template.sudo().send_mail(self.sale_order_id.id, force_send=False)

    # ------------------------------------------------------------------
    # Decisions
    # ------------------------------------------------------------------

    def _check_can_decide(self):
        for request in self:
            if request.state != "pending":
                raise UserError(self.env._("Request %s is already decided.", request.name))
            if not request.can_decide:
                raise AccessError(self.env._(
                    "You are not an approver for %s. Ask a credit manager or one of the "
                    "approvers named on the request.", request.name))

    def action_approve(self):
        self._check_can_decide()
        self._approve()
        return self._continue_documents()

    def _approve(self, auto=False):
        _ = self.env._
        for request in self:
            vals = {
                "state": "approved",
                "decided_by_id": self.env.user.id,
                "decided_on": fields.Datetime.now(),
                "auto_decided": auto,
            }
            request.sudo().write(vals)
            account = request.account_id.sudo()
            if request.request_type == "limit":
                old = account.credit_limit
                account.with_context(prisma_credit_limit_sync=False).write(
                    {"credit_limit": request.new_limit})
                account.message_post(body=_(
                    "Credit limit changed from %(old)s to %(new)s by request %(req)s.",
                    old=account._money(old), new=account._money(request.new_limit),
                    req=request.name))
            elif request.request_type == "extension":
                self.env["prisma.credit.extension"].sudo().create({
                    "account_id": account.id,
                    "amount": request.extension_amount,
                    "date_end": request.extension_end,
                    "reason": request.note or request.name,
                    "request_id": request.id,
                    "approved_by_id": self.env.user.id,
                })
            request._close_activities(_("Approved"))
            doc = request._document()
            if doc and hasattr(doc, "message_post"):
                doc.sudo().message_post(
                    body=_("Credit release %(req)s approved by %(user)s.",
                           req=request.name, user=self.env.user.name),
                    subtype_xmlid="mail.mt_note")
            request.message_post(
                body=_("Approved.") if not auto else _(
                    "Approved automatically: the customer is back within the credit terms."),
                partner_ids=request.requested_by_id.partner_id.ids)

    def _continue_documents(self):
        """Confirm or post the released document when the company wants that."""
        for request in self.filtered(lambda r: r.request_type == "release"):
            if not request.company_id.prisma_credit_auto_continue:
                continue
            doc = request._document()
            if not doc:
                continue
            try:
                with self.env.cr.savepoint():
                    request._continue_document(doc.sudo())
            except Exception as err:  # noqa: BLE001 report back instead of failing the approval
                request.message_post(body=self.env._(
                    "Approved, but the document could not be continued automatically: %s",
                    str(err)))
        return True

    def _continue_document(self, doc):
        """Hook for each document type; bridges add deliveries and others."""
        if doc._name == "sale.order" and doc.state in ("draft", "sent"):
            doc.action_confirm()
        elif doc._name == "account.move" and doc.state == "draft":
            doc.action_post()

    def action_reject(self):
        self._check_can_decide()
        for request in self:
            request.sudo().write({
                "state": "rejected",
                "decided_by_id": self.env.user.id,
                "decided_on": fields.Datetime.now(),
            })
            request._close_activities(self.env._("Rejected"))
            request.message_post(
                body=self.env._("Rejected. %s", request.decision_note or ""),
                partner_ids=request.requested_by_id.partner_id.ids)
        return True

    def action_cancel(self):
        for request in self:
            if request.state != "pending":
                continue
            if self.env.user != request.requested_by_id and not request.can_decide:
                raise AccessError(self.env._("Only the requester or an approver can cancel."))
            request.sudo().state = "cancelled"
            request._close_activities(self.env._("Cancelled"))
        return True

    def action_recheck(self):
        self._recheck_pending(self)
        return True

    def action_open_document(self):
        self.ensure_one()
        doc = self._document()
        if not doc:
            return False
        return {
            "type": "ir.actions.act_window",
            "res_model": doc._name,
            "res_id": doc.id,
            "view_mode": "form",
            "views": [(False, "form")],
        }

    def _close_activities(self, feedback):
        self.sudo().activity_feedback(
            ["prisma_credit_control.activity_credit_approval"], feedback=feedback)

    # ------------------------------------------------------------------

    @api.model
    def _find_release(self, document, amount):
        """An approved release for this document or the order it comes from."""
        sources = document._credit_release_sources() if hasattr(
            document, "_credit_release_sources") else document
        for source in sources:
            approved = self.search([
                ("request_type", "=", "release"),
                ("state", "=", "approved"),
                ("res_model", "=", source._name),
                ("res_id", "=", source.id),
            ], order="decided_on desc", limit=1)
            if not approved:
                continue
            if source == document and approved.currency_id.compare_amounts(
                    amount, approved.amount) > 0:
                continue  # the document grew after the approval
            return approved
        return self.browse()

    @api.model
    def _recheck_pending(self, requests=None):
        """Approve waiting releases on their own once the customer is back within terms."""
        requests = requests or self.search([
            ("state", "=", "pending"), ("request_type", "=", "release")])
        bot = self.env.ref("base.user_root")
        for request in requests.filtered(lambda r: r.request_type == "release"):
            if not request.company_id.prisma_credit_auto_release:
                continue
            account = request.account_id
            account._refresh()
            result = account._evaluate(request.amount)
            if result["level"] in ("allow", "warn"):
                request.with_user(bot)._approve(auto=True)
                request.with_user(bot)._continue_documents()

    @api.model
    def _default_extension_end(self):
        return fields.Date.context_today(self) + relativedelta(months=1)
