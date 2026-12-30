import re

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, ValidationError

# What makes a menu a report: the part of the app it is in, or what it opens.
REPORT_MENUS = {"reporting", "reports", "analysis"}
REPORT_TAG = re.compile(r"report|dashboard")
NOT_REPORTS = ("ir.", "report.paperformat", "global.search.")
ACTION_TYPES = ("ir.actions.act_window", "ir.actions.client", "ir.actions.act_url", "ir.actions.server")
SHIPPED = (
    ("profit_and_loss", "Profit and Loss", True),
    ("financial_position", "Financial Position", True),
    ("cash_and_debts", "Cash and Debts", True),
    ("aged_receivables", "Aged Receivables", False),
    ("aged_payables", "Aged Payables", False),
)



def _is_true(operator, value):
    """Whether a boolean search asks for True: Odoo 20 passes ``in [True]``."""
    if operator in ("in", "not in"):
        wanted = True in value
        return wanted if operator == "in" else not wanted
    return (operator == "=") == bool(value)


class IrUiMenu(models.Model):
    _inherit = "ir.ui.menu"

    global_search_visible = fields.Boolean(
        compute="_compute_global_search_visible", search="_search_global_search_visible",
        help="The current user has this menu.")
    global_search_report = fields.Boolean(
        compute="_compute_global_search_report", search="_search_global_search_report",
        help="The menu opens a report.")

    @api.model
    def _global_search_visible_ids(self):
        """The menus the user really finds. Odoo's own list also has those inside a
        menu that the user does not have; its menu bar leaves them out later."""
        visible = self._visible_menu_ids()
        return {
            menu.id for menu in self.sudo().browse(visible)
            if all(int(parent) in visible for parent in (menu.parent_path or "").split("/") if parent)
        }

    @api.model
    def _global_search_report_ids(self):
        menus = self.sudo().with_context(lang="en_US").search([])
        names = {menu.id: (menu.name or "").strip().lower() for menu in menus}
        reports = set()
        for menu in menus:
            action = menu.action
            if not action or action.type not in ACTION_TYPES:
                continue
            model = action.res_model or "" if action.type == "ir.actions.act_window" else ""
            if model.startswith(NOT_REPORTS):
                continue
            parents = [int(part) for part in (menu.parent_path or "").split("/") if part]
            if (
                any(names.get(parent) in REPORT_MENUS for parent in parents)
                or model.endswith(".report")
                or (model and (action.view_mode or "").startswith(("graph", "pivot")))
                or (action.type == "ir.actions.client" and REPORT_TAG.search(action.tag or ""))
            ):
                reports.add(menu.id)
        return reports

    def _compute_global_search_report(self):
        reports = self._global_search_report_ids()
        for menu in self:
            menu.global_search_report = menu.id in reports

    def _search_global_search_report(self, operator, value):
        return [("id", "in" if _is_true(operator, value) else "not in", list(self._global_search_report_ids()))]

    def _compute_global_search_visible(self):
        visible = self._global_search_visible_ids()
        for menu in self:
            menu.global_search_visible = menu.id in visible

    def _search_global_search_visible(self, operator, value):
        return [("id", "in" if _is_true(operator, value) else "not in", list(self._global_search_visible_ids()))]


class GlobalSearchFinancialReport(models.Model):
    _name = "global.search.financial.report"
    _description = "Global Search Financial Report"
    _order = "sequence, id"

    user_id = fields.Many2one(
        "res.users", string="User", ondelete="cascade", index=True,
        help="Empty for the reports of everyone who has not chosen their own.")
    name = fields.Char(required=True, translate=True)
    active = fields.Boolean(default=True)
    sequence = fields.Integer(default=100)
    kind = fields.Selection(
        [
            ("profit_and_loss", "Profit and Loss"),
            ("financial_position", "Financial Position"),
            ("cash_and_debts", "Cash and Debts"),
            ("aged_receivables", "Aged Receivables"),
            ("aged_payables", "Aged Payables"),
            ("action", "Another report of Odoo"),
        ],
        string="Content", required=True, default="action",
        help="The first five show figures. Another report is a tile that opens it.",
    )
    menu_id = fields.Many2one(
        "ir.ui.menu", string="Report", domain=[("action", "!=", False)], ondelete="cascade",
        help="The menu that opens the report. People who do not have the menu do not get the tile.")

    @api.model
    def fields_get(self, allfields=None, attributes=None):
        """Offer the cards with figures only to those who may see figures."""
        result = super().fields_get(allfields, attributes)
        if "selection" in result.get("kind", {}) and not self.env["global.search.financials"]._is_allowed():
            result["kind"]["selection"] = [
                option for option in result["kind"]["selection"] if option[0] == "action"]
        return result

    @api.onchange("kind", "menu_id")
    def _onchange_name(self):
        labels = dict(self._fields["kind"]._description_selection(self.env))
        for report in self:
            if report.kind == "action":
                if report.menu_id and (not report.name or report.name in labels.values()):
                    report.name = report.menu_id.name
            elif not report.name or report.name in labels.values():
                report.name = labels.get(report.kind)

    @api.constrains("kind", "menu_id")
    def _check_menu(self):
        for report in self:
            action = report.sudo().menu_id.action
            if report.kind == "action" and (not action or action.type not in ACTION_TYPES):
                raise ValidationError(_("Choose the report that \"%s\" opens.", report.name))
            if report.user_id == self.env.user and not report._is_available():
                raise ValidationError(_(
                    "\"%s\" needs access rights that you do not have. Choose another report.", report.name))

    @api.model
    def _create_shipped(self):
        """Once, at installation or upgrade: what is deleted later stays deleted."""
        existing = set(self.with_context(active_test=False).search([("user_id", "=", False)]).mapped("kind"))
        self.create([
            {"name": name, "kind": kind, "active": active, "sequence": index * 10}
            for index, (kind, name, active) in enumerate(SHIPPED, start=1) if kind not in existing
        ])

    @api.model
    def _of_user(self):
        """The user's own reports, or those of the settings until they choose."""
        own = self.with_context(active_test=False).search([("user_id", "=", self.env.uid)])
        return own.filtered("active") if own else self.search([("user_id", "=", False)])

    def _is_available(self):
        """Whether the access rights of the user allow the report."""
        self.ensure_one()
        if self.kind == "action":
            return bool(self._action())
        return self.env["global.search.financials"]._is_allowed()

    @api.model
    def _copy_defaults(self):
        """Give the user their own copy of the reports of the settings to change."""
        for report in self.with_context(active_test=False).search([("user_id", "=", False)]):
            if report._is_available():
                report.copy({"user_id": self.env.uid})

    @api.model
    def action_open_own(self):
        if not self.env.user._is_internal():
            raise AccessError(_("Only internal users can choose their reports."))
        if not self.with_context(active_test=False).search_count([("user_id", "=", self.env.uid)], limit=1):
            self._copy_defaults()
        action = self.env["ir.actions.actions"]._for_xml_id(
            "prisma_global_search.action_global_search_own_financial_report")
        return dict(
            action, domain=[("user_id", "=", self.env.uid)],
            context={"active_test": False, "default_user_id": self.env.uid})

    def action_restore_defaults(self):
        """All own reports, whichever lines are selected."""
        self.with_context(active_test=False).search([("user_id", "=", self.env.uid)]).unlink()
        self._copy_defaults()
        return {"type": "ir.actions.client", "tag": "soft_reload"}

    def _action(self):
        """The action of another report, or None when this user has no such menu."""
        self.ensure_one()
        menu = self.sudo().menu_id
        # Covers the groups of the menu and the access to what it opens.
        if not menu or menu.id not in self.env["ir.ui.menu"]._global_search_visible_ids():
            return None
        action = menu.action
        if not action or action.type not in ACTION_TYPES:
            return None
        return action._get_action_dict()
