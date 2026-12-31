from odoo import api, fields, models


class ResCompany(models.Model):
    _inherit = "res.company"

    prisma_credit_enabled = fields.Boolean(string="Credit Control Active", default=True)
    prisma_credit_policy_id = fields.Many2one(
        "prisma.credit.policy", string="Default Credit Policy",
        domain="[('company_id', '=', id)]")
    prisma_credit_show_banner = fields.Boolean(string="Credit Banner", default=True)
    prisma_credit_note_on_warning = fields.Boolean(string="Note on Warnings", default=True)
    prisma_credit_notify_approvers = fields.Boolean(string="Notify Approvers", default=True)
    prisma_credit_notify_customer = fields.Boolean(string="Tell the Customer", default=False)
    prisma_credit_customer_template_id = fields.Many2one(
        "mail.template", string="Customer Email",
        domain="[('model', '=', 'sale.order')]")
    prisma_credit_auto_continue = fields.Boolean(
        string="Continue After Approval", default=True)
    prisma_credit_auto_release = fields.Boolean(string="Release on Payment", default=True)
    prisma_credit_manager_self_approve = fields.Boolean(
        string="Managers Approve on the Spot", default=True)
    prisma_credit_review_reminders = fields.Boolean(string="Review Reminders", default=True)
    prisma_credit_controller_id = fields.Many2one(
        "res.users", string="Credit Controller", domain="[('share', '=', False)]")

    @api.model_create_multi
    def create(self, vals_list):
        companies = super().create(vals_list)
        Policy = self.env["prisma.credit.policy"].sudo()
        for company in companies.filtered(lambda c: not c.prisma_credit_policy_id):
            company.prisma_credit_policy_id = Policy.create({
                "name": self.env._("Standard terms"),
                "company_id": company.id,
            })
        return companies
