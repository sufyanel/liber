from odoo import api, fields, models

ACTIONS = [
    ("allow", "Allow"),
    ("warn", "Warn only"),
    ("hold", "Hold for approval"),
    ("block", "Block"),
]

# Higher number wins when several rules apply to one document.
LEVEL_RANK = {"allow": 0, "warn": 1, "hold": 2, "block": 3}


class PrismaCreditPolicy(models.Model):
    _name = "prisma.credit.policy"
    _description = "Credit Policy"
    _inherit = ["mail.thread"]
    _order = "sequence, id"

    name = fields.Char(required=True, translate=True, tracking=True)
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    company_id = fields.Many2one(
        "res.company", required=True, default=lambda self: self.env.company, index=True)
    currency_id = fields.Many2one(related="company_id.currency_id")
    note = fields.Text(string="Description")

    # Assignment
    category_ids = fields.Many2many(
        "res.partner.category", string="Customer Tags",
        help="Customers with one of these tags get this policy unless their credit file names "
             "another one.")

    # Limits
    default_limit = fields.Monetary(
        string="Starting Limit", currency_field="currency_id", tracking=True,
        help="Limit used for customers on this policy who have no limit of their own. "
             "Leave at 0 to use no starting limit.")
    no_limit_action = fields.Selection(
        ACTIONS, string="Customers Without a Limit", default="allow", required=True,
        tracking=True,
        help="What happens when a customer has no limit at all. Choose Hold for approval to "
             "make sure new customers are checked before their first sale on credit.")
    warning_percent = fields.Float(
        string="Warn From (%)", default=90.0, tracking=True,
        help="Show a warning once the customer uses this share of the limit.")
    tolerance_percent = fields.Float(
        string="Tolerance (%)", default=0.0, tracking=True,
        help="Allowed excess over the limit before the over limit action applies.")
    over_limit_action = fields.Selection(
        ACTIONS, string="Over the Limit", default="warn", required=True, tracking=True)

    # Overdue
    overdue_check = fields.Boolean(string="Check Overdue Invoices", default=True, tracking=True)
    overdue_days = fields.Integer(
        string="Grace Days", default=0, tracking=True,
        help="An invoice counts as overdue only after this many days past its due date.")
    overdue_min_amount = fields.Monetary(
        string="Ignore Overdue Below", currency_field="currency_id", tracking=True,
        help="Small overdue balances under this amount are ignored.")
    overdue_action = fields.Selection(
        ACTIONS, string="Overdue Action", default="warn", required=True, tracking=True)

    # Manual hold
    hold_action = fields.Selection(
        [("hold", "Hold for approval"), ("block", "Block")],
        string="Customer on Hold", default="hold", required=True, tracking=True)

    # What counts as exposure
    include_open_invoices = fields.Boolean(
        string="Open Invoices", default=True,
        help="Posted invoices and credit notes that are not fully paid.")
    include_unallocated_payments = fields.Boolean(
        string="Deduct Unallocated Payments", default=True,
        help="Payments received but not yet matched to an invoice reduce the exposure.")
    include_uninvoiced_orders = fields.Boolean(
        string="Confirmed Orders Not Invoiced", default=True)
    include_draft_invoices = fields.Boolean(string="Draft Invoices", default=False)

    # Where the checks run
    check_sale = fields.Boolean(string="Quotation Confirmation", default=True, tracking=True)
    check_invoice = fields.Boolean(string="Invoice Posting", default=True, tracking=True)
    check_delivery = fields.Boolean(string="Delivery Validation", default=False, tracking=True)
    check_pos = fields.Boolean(
        string="Point of Sale Customer Account", default=True, tracking=True)
    check_website = fields.Boolean(string="Website Pay Later", default=True, tracking=True)
    skip_paid_orders = fields.Boolean(
        string="Skip Orders Paid Online", default=True,
        help="Orders already paid in full by an online payment are not checked.")

    # Reviews
    review_months = fields.Integer(
        string="Review Every (Months)", default=12,
        help="Credit files on this policy are due for review this many months after the last "
             "review. Set 0 to switch reviews off.")

    customer_count = fields.Integer(compute="_compute_customer_count")

    _warning_percent_range = models.Constraint(
        "CHECK(warning_percent >= 0 AND warning_percent <= 100)",
        "The warning percentage must be between 0 and 100.",
    )
    _tolerance_positive = models.Constraint(
        "CHECK(tolerance_percent >= 0)", "The tolerance cannot be negative.")

    def _compute_customer_count(self):
        data = self.env["prisma.credit.account"]._read_group(
            [("effective_policy_id", "in", self.ids)], ["effective_policy_id"], ["__count"])
        counts = {policy.id: count for policy, count in data}
        for policy in self:
            policy.customer_count = counts.get(policy.id, 0)

    def action_view_customers(self):
        self.ensure_one()
        action = self.env["ir.actions.act_window"]._for_xml_id(
            "prisma_credit_control.action_credit_account")
        action["domain"] = [("effective_policy_id", "=", self.id)]
        action["context"] = {"default_policy_id": self.id}
        return action

    @api.model
    def _for_partner(self, partner, company):
        """Return the policy that applies to a commercial partner in a company."""
        tag_policy = self.search([
            ("company_id", "=", company.id),
            ("category_ids", "in", partner.category_id.ids),
        ], limit=1) if partner.category_id else self.browse()
        return tag_policy or company.prisma_credit_policy_id
