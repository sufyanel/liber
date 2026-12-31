import logging
from collections import defaultdict
from dateutil.relativedelta import relativedelta

from odoo import SUPERUSER_ID, api, fields, models
from odoo.exceptions import RedirectWarning, UserError
from odoo.modules import module
from odoo.tools import formatLang

from .credit_policy import LEVEL_RANK

_logger = logging.getLogger(__name__)

STATUS = [
    ("none", "No limit"),
    ("ok", "In good standing"),
    ("warning", "Close to limit"),
    ("over", "Over limit"),
    ("overdue", "Overdue"),
    ("hold", "On hold"),
]

CHECKPOINTS = [
    ("sale", "Quotation confirmation"),
    ("invoice", "Invoice posting"),
    ("delivery", "Delivery validation"),
    ("pos", "Point of Sale"),
    ("website", "Website checkout"),
    ("manual", "Manual check"),
]


class PrismaCreditAccount(models.Model):
    _name = "prisma.credit.account"
    _description = "Customer Credit File"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _order = "usage_percent desc, id"
    _rec_name = "partner_id"

    partner_id = fields.Many2one(
        "res.partner", string="Customer", required=True, index=True, ondelete="cascade",
        domain="[('parent_id', '=', False)]")
    company_id = fields.Many2one(
        "res.company", required=True, default=lambda self: self.env.company, index=True)
    currency_id = fields.Many2one(related="company_id.currency_id", store=True)
    active = fields.Boolean(default=True)
    user_id = fields.Many2one(
        "res.users", string="Credit Controller", tracking=True,
        domain="[('share', '=', False)]")
    salesperson_id = fields.Many2one(related="partner_id.user_id", string="Salesperson")
    category_ids = fields.Many2many(related="partner_id.category_id", string="Tags")

    policy_id = fields.Many2one(
        "prisma.credit.policy", string="Policy Override", tracking=True,
        domain="[('company_id', '=', company_id)]",
        help="Leave empty to use the policy of the customer's tags or the company default.")
    effective_policy_id = fields.Many2one(
        "prisma.credit.policy", string="Policy", compute="_compute_effective_policy",
        store=True, index=True)

    credit_limit = fields.Monetary(
        string="Credit Limit", tracking=True,
        help="Agreed limit for this customer. 0 means no limit of its own; the policy's "
             "starting limit then applies.")
    can_edit_limit = fields.Boolean(compute="_compute_can_edit_limit")
    extension_amount = fields.Monetary(
        string="Temporary Increase", compute="_compute_extension_amount")
    effective_limit = fields.Monetary(string="Limit in Use", readonly=True)

    on_hold = fields.Boolean(string="On Hold", tracking=True)
    hold_reason = fields.Char(tracking=True)
    hold_date = fields.Date(readonly=True)
    exempt = fields.Boolean(
        string="Exempt", tracking=True,
        help="Exempt customers are never warned, held or blocked. Use it for staff, sister "
             "companies or cash customers.")

    # Figures, refreshed by every check, the scheduled job and the Refresh button
    receivable = fields.Monetary(string="Open Invoices", readonly=True)
    unallocated = fields.Monetary(string="Unallocated Payments", readonly=True)
    uninvoiced = fields.Monetary(string="Orders Not Invoiced", readonly=True)
    draft_invoiced = fields.Monetary(string="Draft Invoices", readonly=True)
    other_exposure = fields.Monetary(
        string="Other Open Sales", readonly=True,
        help="Sales not yet in the books, such as Point of Sale orders on the customer "
             "account while the session is still open.")
    exposure = fields.Monetary(string="Exposure", readonly=True)
    available = fields.Monetary(string="Available", readonly=True)
    usage_percent = fields.Float(string="Used (%)", readonly=True, aggregator="avg")
    overdue_amount = fields.Monetary(string="Overdue", readonly=True)
    oldest_overdue_days = fields.Integer(string="Days Overdue", readonly=True, aggregator="max")
    aged_current = fields.Monetary(string="Not Due", readonly=True)
    aged_1_30 = fields.Monetary(string="1 to 30 Days", readonly=True)
    aged_31_60 = fields.Monetary(string="31 to 60 Days", readonly=True)
    aged_61_90 = fields.Monetary(string="61 to 90 Days", readonly=True)
    aged_90 = fields.Monetary(string="Over 90 Days", readonly=True)
    status = fields.Selection(STATUS, readonly=True, default="none", index=True, tracking=True)
    status_note = fields.Text(readonly=True)
    refreshed_on = fields.Datetime(readonly=True)

    last_review_date = fields.Date(tracking=True)
    next_review_date = fields.Date(tracking=True, index=True)

    request_ids = fields.One2many("prisma.credit.request", "account_id")
    extension_ids = fields.One2many("prisma.credit.extension", "account_id")
    event_ids = fields.One2many("prisma.credit.event", "account_id")
    pending_request_count = fields.Integer(compute="_compute_counts")
    event_count = fields.Integer(compute="_compute_counts")

    _partner_company_unique = models.Constraint(
        "UNIQUE(partner_id, company_id)", "A customer has one credit file per company.")

    # ------------------------------------------------------------------
    # Computes
    # ------------------------------------------------------------------

    @api.depends("policy_id", "partner_id.category_id", "company_id.prisma_credit_policy_id")
    def _compute_effective_policy(self):
        Policy = self.env["prisma.credit.policy"]
        for account in self:
            account.effective_policy_id = account.policy_id or Policy._for_partner(
                account.partner_id, account.company_id)

    @api.depends("extension_ids.state", "extension_ids.date_start",
                 "extension_ids.date_end", "extension_ids.amount")
    def _compute_extension_amount(self):
        today = fields.Date.context_today(self)
        for account in self:
            account.extension_amount = sum(
                ext.amount for ext in account.extension_ids
                if ext.state == "approved" and ext.date_start <= today
                and (not ext.date_end or ext.date_end >= today))

    @api.depends_context("uid")
    def _compute_can_edit_limit(self):
        manager = self.env.user.has_group("prisma_credit_control.group_credit_manager")
        for account in self:
            account.can_edit_limit = manager

    def _compute_counts(self):
        Request = self.env["prisma.credit.request"]
        Event = self.env["prisma.credit.event"]
        pending = dict(Request._read_group(
            [("account_id", "in", self.ids), ("state", "=", "pending")],
            ["account_id"], ["__count"]))
        events = dict(Event._read_group(
            [("account_id", "in", self.ids)], ["account_id"], ["__count"]))
        for account in self:
            account.pending_request_count = pending.get(account, 0)
            account.event_count = events.get(account, 0)

    @api.depends("partner_id", "company_id")
    def _compute_display_name(self):
        multi = len(self.env.user.company_ids) > 1
        for account in self:
            name = account.partner_id.display_name or ""
            if multi and account.company_id:
                name = f"{name} ({account.company_id.name})"
            account.display_name = name

    # ------------------------------------------------------------------
    # Keeping the limit in step with the contact
    # ------------------------------------------------------------------

    @api.model_create_multi
    def create(self, vals_list):
        accounts = super().create(vals_list)
        for account, vals in zip(accounts, vals_list):
            if "credit_limit" in vals:
                account._push_limit_to_partner()
            elif not account.credit_limit:
                account.with_context(prisma_credit_limit_sync=True).credit_limit = \
                    account._partner_limit()
        accounts._refresh()
        return accounts

    def write(self, vals):
        if "credit_limit" in vals and not self.env.context.get("prisma_credit_limit_sync"):
            if not self.env.su and not self.env.user.has_group(
                    "prisma_credit_control.group_credit_manager"):
                raise UserError(self.env._(
                    "Only a credit manager can change a credit limit. Use Request Limit Change "
                    "so the change is approved and recorded."))
        if vals.get("on_hold"):
            vals.setdefault("hold_date", fields.Date.context_today(self))
        elif "on_hold" in vals:
            vals["hold_date"] = False
        res = super().write(vals)
        if "credit_limit" in vals and not self.env.context.get("prisma_credit_limit_sync"):
            self._push_limit_to_partner()
        if {"credit_limit", "policy_id", "on_hold", "exempt"} & set(vals):
            self._refresh()
        return res

    def _partner_limit(self):
        self.ensure_one()
        return self.partner_id.sudo().with_company(self.company_id).credit_limit or 0.0

    def _push_limit_to_partner(self):
        for account in self:
            partner = account.partner_id.sudo().with_company(account.company_id).with_context(
                prisma_credit_limit_sync=True)
            if partner.credit_limit != account.credit_limit:
                partner.credit_limit = account.credit_limit

    # ------------------------------------------------------------------
    # Finding and creating credit files
    # ------------------------------------------------------------------

    @api.model
    def _get_for(self, partner, company=None, create=True):
        company = company or self.env.company
        commercial = partner.commercial_partner_id
        account = self.sudo().with_context(active_test=False).search(
            [("partner_id", "=", commercial.id), ("company_id", "=", company.id)], limit=1)
        if not account and create and commercial:
            account = self.sudo().create({"partner_id": commercial.id, "company_id": company.id})
        return account

    @api.model
    def _sync_all_accounts(self, company=None):
        """Create credit files for customers who have a limit or an open balance."""
        self = self.sudo()
        companies = company or self.env["res.company"].search([])
        for company in companies:
            AML = self.env["account.move.line"].sudo()
            groups = AML._read_group(
                [("company_id", "=", company.id), ("parent_state", "=", "posted"),
                 ("account_id.account_type", "=", "asset_receivable"),
                 ("reconciled", "=", False), ("partner_id", "!=", False)],
                ["partner_id"], [])
            partners = self.env["res.partner"].browse(
                [p.id for (p,) in groups]).commercial_partner_id
            orders = self.env["sale.order"].sudo()._read_group(
                [("company_id", "=", company.id), ("state", "=", "sale")],
                ["partner_invoice_id"], [])
            partners |= self.env["res.partner"].browse(
                [p.id for (p,) in orders]).commercial_partner_id
            limited = self.env["res.partner"].sudo().with_company(company).search(
                [("parent_id", "=", False), ("credit_limit", ">", 0)])
            partners |= limited
            existing = self.with_context(active_test=False).search(
                [("company_id", "=", company.id), ("partner_id", "in", partners.ids)]
            ).partner_id
            missing = partners - existing
            if missing:
                self.create([{"partner_id": p.id, "company_id": company.id} for p in missing])

    # ------------------------------------------------------------------
    # Figures
    # ------------------------------------------------------------------

    def _refresh(self):
        """Recompute every figure and the status from the books."""
        if not self:
            return
        today = fields.Date.context_today(self)
        by_company = defaultdict(lambda: self.browse())
        for account in self:
            by_company[account.company_id] |= account
        for company, accounts in by_company.items():
            figures = accounts._collect_figures(company, today)
            for account in accounts:
                vals = figures.get(account.partner_id.id, {})
                vals = account._finish_figures(vals)
                account.with_context(
                    prisma_credit_limit_sync=True, tracking_disable=True
                ).sudo().write(vals)

    def _collect_figures(self, company, today):
        partners = self.partner_id
        result = defaultdict(lambda: defaultdict(float))
        AML = self.env["account.move.line"].sudo()
        lines = AML.search_read([
            ("company_id", "=", company.id),
            ("parent_state", "=", "posted"),
            ("account_id.account_type", "=", "asset_receivable"),
            ("reconciled", "=", False),
            # paid by a registered payment without journal entry, waiting for the bank
            ("move_id.payment_state", "not in", ("in_payment", "paid")),
            ("partner_id.commercial_partner_id", "in", partners.ids),
        ], ["partner_id", "amount_residual", "date_maturity", "date"])
        commercial = {
            p.id: p.commercial_partner_id.id
            for p in self.env["res.partner"].browse({l["partner_id"][0] for l in lines})
        }
        for line in lines:
            pid = commercial[line["partner_id"][0]]
            residual = line["amount_residual"]
            row = result[pid]
            if residual < 0:
                row["unallocated"] += residual
                continue
            row["receivable"] += residual
            due = line["date_maturity"] or line["date"]
            late = (today - due).days if due else 0
            if late <= 0:
                row["aged_current"] += residual
            elif late <= 30:
                row["aged_1_30"] += residual
            elif late <= 60:
                row["aged_31_60"] += residual
            elif late <= 90:
                row["aged_61_90"] += residual
            else:
                row["aged_90"] += residual
            row.setdefault("_late", [])
            if late > 0:
                row["_late"].append((late, residual))

        orders = self.env["sale.order"].sudo().search([
            ("company_id", "=", company.id),
            ("state", "=", "sale"),
            ("invoicing_closed", "=", False),
            ("partner_invoice_id.commercial_partner_id", "in", partners.ids),
        ])
        for order in orders:
            amount = order.amount_to_invoice
            if not amount:
                continue
            if order.currency_id != company.currency_id:
                amount = order.currency_id._convert(
                    amount, company.currency_id, company, today)
            result[order.partner_invoice_id.commercial_partner_id.id]["uninvoiced"] += amount

        drafts = self.env["account.move"].sudo()._read_group([
            ("company_id", "=", company.id),
            ("state", "=", "draft"),
            ("move_type", "in", ("out_invoice", "out_refund")),
            ("partner_id.commercial_partner_id", "in", partners.ids),
        ], ["partner_id"], ["amount_total_signed:sum"])
        for partner, amount in drafts:
            result[partner.commercial_partner_id.id]["draft_invoiced"] += amount
        for pid, amount in self._collect_other_exposure(company, partners).items():
            result[pid]["other"] += amount
        return result

    def _collect_other_exposure(self, company, partners):
        """Hook: amounts per commercial partner id from apps that sell on credit
        before anything reaches the books."""
        return {}

    def _finish_figures(self, row):
        self.ensure_one()
        policy = self.effective_policy_id
        today = fields.Date.context_today(self)
        grace = policy.overdue_days if policy else 0
        late_items = row.get("_late", [])
        overdue = sum(amount for late, amount in late_items if late > grace)
        oldest = max([late for late, amount in late_items if late > grace], default=0)
        receivable = row.get("receivable", 0.0)
        unallocated = row.get("unallocated", 0.0)
        uninvoiced = row.get("uninvoiced", 0.0)
        draft = row.get("draft_invoiced", 0.0)
        other = row.get("other", 0.0)
        exposure = 0.0
        if not policy or policy.include_open_invoices:
            exposure += receivable
        if not policy or policy.include_unallocated_payments:
            exposure += unallocated
        if not policy or policy.include_uninvoiced_orders:
            exposure += uninvoiced + other
        if policy and policy.include_draft_invoices:
            exposure += draft
        limit = self.credit_limit or (policy.default_limit if policy else 0.0)
        limit += self.extension_amount
        vals = {
            "receivable": receivable,
            "unallocated": unallocated,
            "uninvoiced": uninvoiced,
            "draft_invoiced": draft,
            "other_exposure": other,
            "exposure": exposure,
            "effective_limit": limit,
            "available": limit - exposure if limit else 0.0,
            "usage_percent": (exposure / limit * 100.0) if limit else 0.0,
            "overdue_amount": overdue,
            "oldest_overdue_days": oldest,
            "aged_current": row.get("aged_current", 0.0),
            "aged_1_30": row.get("aged_1_30", 0.0),
            "aged_31_60": row.get("aged_31_60", 0.0),
            "aged_61_90": row.get("aged_61_90", 0.0),
            "aged_90": row.get("aged_90", 0.0),
            "refreshed_on": fields.Datetime.now(),
        }
        # status uses the fresh numbers
        snapshot = dict(vals)
        result = self._evaluate(0.0, figures=snapshot)
        vals["status"] = self._status_from(result, snapshot)
        vals["status_note"] = "\n".join(text for _lvl, _code, text in result["reasons"]) or False
        if not self.next_review_date and policy and policy.review_months:
            base = self.last_review_date or today
            vals["next_review_date"] = base + relativedelta(months=policy.review_months)
        return vals

    def _status_from(self, result, figures):
        codes = {code for _lvl, code, _txt in result["reasons"]}
        if self.on_hold:
            return "hold"
        if "over" in codes:
            return "over"
        if "overdue" in codes:
            return "overdue"
        if "near" in codes:
            return "warning"
        if not figures["effective_limit"]:
            return "none"
        return "ok"

    # ------------------------------------------------------------------
    # The check itself
    # ------------------------------------------------------------------

    def _money(self, amount):
        return formatLang(self.env, amount, currency_obj=self.currency_id)

    def _evaluate(self, amount, figures=None):
        """Judge a new amount against the policy.

        Returns a dict with the overall level and the reasons behind it. The
        figures are read from the file unless fresh ones are passed in.
        """
        self.ensure_one()
        _ = self.env._
        policy = self.effective_policy_id
        if figures is None:
            figures = {
                "exposure": self.exposure,
                "effective_limit": self.effective_limit,
                "overdue_amount": self.overdue_amount,
                "oldest_overdue_days": self.oldest_overdue_days,
            }
        limit = figures["effective_limit"]
        projected = figures["exposure"] + amount
        reasons = []
        if self.exempt or not policy:
            return {"level": "allow", "reasons": [], "limit": limit,
                    "projected": projected, "figures": figures}

        if self.on_hold:
            reasons.append((policy.hold_action, "hold", _(
                "%(name)s is on credit hold. Reason: %(reason)s",
                name=self.partner_id.name, reason=self.hold_reason or _("not given"))))

        if not limit:
            if policy.no_limit_action != "allow":
                reasons.append((policy.no_limit_action, "nolimit", _(
                    "%(name)s has no credit limit yet.", name=self.partner_id.name)))
        else:
            allowed = limit * (1 + (policy.tolerance_percent or 0.0) / 100.0)
            if projected > allowed and self.currency_id.compare_amounts(projected, allowed) > 0:
                reasons.append((policy.over_limit_action, "over", _(
                    "Credit limit %(limit)s would be exceeded by %(excess)s "
                    "(exposure %(exposure)s including this document).",
                    limit=self._money(limit), excess=self._money(projected - limit),
                    exposure=self._money(projected))))
            elif policy.warning_percent and projected >= limit * policy.warning_percent / 100.0:
                reasons.append(("warn", "near", _(
                    "%(name)s is using %(pct)s%% of the credit limit %(limit)s.",
                    name=self.partner_id.name,
                    pct=round(projected / limit * 100.0), limit=self._money(limit))))

        if (policy.overdue_check and figures["overdue_amount"] > 0
                and figures["overdue_amount"] > (policy.overdue_min_amount or 0.0)):
            reasons.append((policy.overdue_action, "overdue", _(
                "%(amount)s is overdue; the oldest invoice is %(days)s days late.",
                amount=self._money(figures["overdue_amount"]),
                days=figures["oldest_overdue_days"])))

        reasons = [r for r in reasons if r[0] != "allow"]
        level = "allow"
        for lvl, _code, _txt in reasons:
            if LEVEL_RANK[lvl] > LEVEL_RANK[level]:
                level = lvl
        return {"level": level, "reasons": reasons, "limit": limit,
                "projected": projected, "figures": figures}

    def _message(self, result, document_name=None):
        _ = self.env._
        lines = []
        if document_name:
            lines.append(_("Credit check for %(doc)s:", doc=document_name))
        lines += [text for _lvl, _code, text in result["reasons"]]
        if result["limit"]:
            lines.append(_("Limit %(limit)s, available before this document %(avail)s.",
                           limit=self._money(result["limit"]),
                           avail=self._money(result["limit"] - result["figures"]["exposure"])))
        return "\n".join(lines)

    @api.model
    def _check_document(self, document, checkpoint, amount, partner=None, company=None):
        """Run the credit check for a document and raise when it must stop.

        Returns the evaluation (or None when nothing was checked) so callers that
        must not raise, such as payment processing, can decide themselves.
        """
        company = company or document.company_id
        if not company.prisma_credit_enabled or self.env.context.get("prisma_credit_skip"):
            return None
        partner = partner or document.partner_id
        if not partner:
            return None
        account = self._get_for(partner, company)
        if not account or not account.active:
            return None
        policy = account.effective_policy_id
        if not policy or not policy[f"check_{checkpoint}"]:
            return None
        account._refresh()
        result = account._evaluate(amount)
        level = result["level"]
        if level == "allow":
            return result
        release = self.env["prisma.credit.request"].sudo()._find_release(document, amount)
        if release and level in ("hold", "block"):
            account._log_event(document, checkpoint, amount, result, "released",
                               request=release)
            return dict(result, level="allow", released=True)

        message = account._message(result, document.display_name)
        if level == "warn":
            account._log_event(document, checkpoint, amount, result, "warned")
            if hasattr(document, "message_post") and company.prisma_credit_note_on_warning:
                document.sudo().message_post(body=message, subtype_xmlid="mail.mt_note")
            return result

        if self.env.context.get("prisma_credit_soft"):
            account._log_event(document, checkpoint, amount, result,
                               "held" if level == "hold" else "blocked", separate=False)
            return result

        account._log_event(document, checkpoint, amount, result,
                           "held" if level == "hold" else "blocked", separate=True)
        is_manager = self.env.user.has_group("prisma_credit_control.group_credit_manager")
        if level == "block" and not is_manager:
            raise UserError(message + "\n\n" + self.env._(
                "This customer is blocked. Only a credit manager can release it."))
        action = account._request_action(document, checkpoint, amount, message)
        button = self.env._("Approve and Continue") if is_manager and \
            company.prisma_credit_manager_self_approve else self.env._("Request Approval")
        raise RedirectWarning(message, action, button)

    def _request_action(self, document, checkpoint, amount, message):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Credit Approval"),
            "res_model": "prisma.credit.request.wizard",
            "view_mode": "form",
            "views": [(False, "form")],
            "target": "new",
            "context": {
                "default_account_id": self.id,
                "default_request_type": "release",
                "default_res_model": document._name,
                "default_res_id": document.id,
                "default_checkpoint": checkpoint,
                "default_amount": amount,
                "default_check_message": message,
            },
        }

    def _log_event(self, document, checkpoint, amount, result, outcome, request=None,
                   separate=False):
        """Record a check. Held and blocked checks are written in their own
        transaction so the record survives the error shown to the user."""
        self.ensure_one()
        vals = {
            "account_id": self.id,
            "company_id": self.company_id.id,
            "checkpoint": checkpoint,
            "res_model": document._name if document else False,
            "res_id": document.id if document else False,
            "document_name": document.display_name if document else False,
            "amount": amount,
            "exposure": result["figures"]["exposure"],
            "credit_limit": result["limit"],
            "outcome": outcome,
            "message": "\n".join(t for _l, _c, t in result["reasons"]),
            "user_id": self.env.uid,
            "request_id": request.id if request else False,
        }
        if not separate or module.current_test:
            self.env["prisma.credit.event"].sudo().create(vals)
            return
        try:
            with self.env.registry.cursor() as cr:
                env = api.Environment(cr, SUPERUSER_ID, {})
                account = env["prisma.credit.account"].browse(self.id).exists()
                if not account:
                    account = env["prisma.credit.account"]._get_for(
                        env["res.partner"].browse(self.partner_id.id),
                        env["res.company"].browse(self.company_id.id))
                vals["account_id"] = account.id
                env["prisma.credit.event"].create(vals)
        except Exception:  # noqa: BLE001 the log must never stop the user
            _logger.warning("Could not record credit event", exc_info=True)

    # ------------------------------------------------------------------
    # Buttons
    # ------------------------------------------------------------------

    def action_refresh(self):
        self._refresh()
        return True

    def action_put_on_hold(self):
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Put on Hold"),
            "res_model": "prisma.credit.hold.wizard",
            "view_mode": "form",
            "target": "new",
            "context": {"default_account_ids": self.ids},
        }

    def action_release_hold(self):
        self.write({"on_hold": False, "hold_reason": False})
        for account in self:
            account.message_post(body=self.env._("Credit hold removed."))
        return True

    def action_mark_reviewed(self):
        today = fields.Date.context_today(self)
        for account in self:
            months = account.effective_policy_id.review_months
            account.write({
                "last_review_date": today,
                "next_review_date": today + relativedelta(months=months) if months else False,
            })
            account.activity_feedback(
                ["prisma_credit_control.activity_credit_review"],
                feedback=self.env._("Reviewed"))
        return True

    def _wizard_action(self, request_type):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Credit Request"),
            "res_model": "prisma.credit.request.wizard",
            "view_mode": "form",
            "views": [(False, "form")],
            "target": "new",
            "context": {
                "default_account_id": self.id,
                "default_request_type": request_type,
                "default_new_limit": self.credit_limit,
            },
        }

    def action_request_limit(self):
        return self._wizard_action("limit")

    def action_request_extension(self):
        return self._wizard_action("extension")

    def action_view_requests(self):
        self.ensure_one()
        action = self.env["ir.actions.act_window"]._for_xml_id(
            "prisma_credit_control.action_credit_request")
        action["domain"] = [("account_id", "=", self.id)]
        action["context"] = {"default_account_id": self.id}
        return action

    def action_view_events(self):
        self.ensure_one()
        action = self.env["ir.actions.act_window"]._for_xml_id(
            "prisma_credit_control.action_credit_event")
        action["domain"] = [("account_id", "=", self.id)]
        return action

    def action_view_open_items(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Open Items"),
            "res_model": "account.move.line",
            "view_mode": "list",
            "domain": [
                ("company_id", "=", self.company_id.id),
                ("parent_state", "=", "posted"),
                ("account_id.account_type", "=", "asset_receivable"),
                ("reconciled", "=", False),
                ("partner_id", "child_of", self.partner_id.id),
            ],
            "context": {"create": False},
        }

    def _statement_lines(self):
        self.ensure_one()
        return self.env["account.move.line"].sudo().search([
            ("company_id", "=", self.company_id.id),
            ("parent_state", "=", "posted"),
            ("account_id.account_type", "=", "asset_receivable"),
            ("reconciled", "=", False),
            ("partner_id", "child_of", self.partner_id.id),
        ], order="date_maturity, date, id")

    def _days_late(self, line):
        due = line.date_maturity or line.date
        days = (fields.Date.context_today(self) - due).days if due else 0
        return max(days, 0)

    def action_print_statement(self):
        return self.env.ref("prisma_credit_control.action_report_credit_statement").report_action(
            self)

    # ------------------------------------------------------------------
    # Scheduled jobs
    # ------------------------------------------------------------------

    @api.model
    def _cron_refresh(self):
        self._sync_all_accounts()
        accounts = self.search([("active", "=", True)])
        for start in range(0, len(accounts), 200):
            batch = accounts[start:start + 200]
            batch._refresh()
            if not module.current_test:
                self.env.cr.commit()
        self.env["prisma.credit.extension"]._expire()
        self.env["prisma.credit.request"]._recheck_pending()

    @api.model
    def _cron_reviews(self):
        today = fields.Date.context_today(self)
        activity_type = self.env.ref(
            "prisma_credit_control.activity_credit_review", raise_if_not_found=False)
        if not activity_type:
            return
        due = self.search([("next_review_date", "<=", today), ("active", "=", True)])
        for account in due:
            if not account.company_id.prisma_credit_review_reminders:
                continue
            if account.activity_ids.filtered(lambda a: a.activity_type_id == activity_type):
                continue
            user = account.user_id or account.company_id.prisma_credit_controller_id \
                or self.env.ref("base.user_admin", raise_if_not_found=False)
            account.activity_schedule(
                "prisma_credit_control.activity_credit_review",
                date_deadline=account.next_review_date,
                user_id=user.id if user else self.env.uid,
                summary=self.env._("Credit review due"))
