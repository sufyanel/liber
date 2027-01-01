from odoo import api, fields, models


class PrismaCreditApprovalLevel(models.Model):
    _name = "prisma.credit.approval.level"
    _description = "Credit Approval Level"
    _order = "company_id, max_amount_sort, sequence, id"

    name = fields.Char(required=True, translate=True)
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    company_id = fields.Many2one(
        "res.company", required=True, default=lambda self: self.env.company, index=True)
    currency_id = fields.Many2one(related="company_id.currency_id")
    max_amount = fields.Monetary(
        string="Up To", currency_field="currency_id",
        help="Largest amount over the limit these approvers may release. "
             "Leave at 0 for no upper amount.")
    max_amount_sort = fields.Float(compute="_compute_max_amount_sort", store=True)
    user_ids = fields.Many2many(
        "res.users", string="Approvers", required=True,
        domain="[('share', '=', False)]")
    request_types = fields.Selection(
        [("all", "All requests"), ("release", "Document releases only"),
         ("limit", "Limit changes only")],
        default="all", required=True, string="Applies To")

    @api.depends("max_amount")
    def _compute_max_amount_sort(self):
        for level in self:
            level.max_amount_sort = level.max_amount or 1e18

    @api.model
    def _approvers_for(self, company, amount, request_type):
        """Users allowed to decide a request of this size; credit managers when nothing fits."""
        kinds = ["all", "release" if request_type == "release" else "limit"]
        levels = self.search([("company_id", "=", company.id), ("request_types", "in", kinds)])
        for level in levels:
            if not level.max_amount or amount <= level.max_amount:
                return level.user_ids
        group = self.env.ref("prisma_credit_control.group_credit_manager")
        return group.all_user_ids.filtered(
            lambda u: company in u.company_ids and not u.share)
