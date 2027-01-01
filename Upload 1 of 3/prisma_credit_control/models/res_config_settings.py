from odoo import fields, models


class ResConfigSettings(models.TransientModel):
    _inherit = "res.config.settings"

    prisma_credit_enabled = fields.Boolean(
        related="company_id.prisma_credit_enabled", readonly=False)
    prisma_credit_policy_id = fields.Many2one(
        related="company_id.prisma_credit_policy_id", readonly=False)
    prisma_credit_show_banner = fields.Boolean(
        related="company_id.prisma_credit_show_banner", readonly=False)
    prisma_credit_note_on_warning = fields.Boolean(
        related="company_id.prisma_credit_note_on_warning", readonly=False)
    prisma_credit_notify_approvers = fields.Boolean(
        related="company_id.prisma_credit_notify_approvers", readonly=False)
    prisma_credit_notify_customer = fields.Boolean(
        related="company_id.prisma_credit_notify_customer", readonly=False)
    prisma_credit_customer_template_id = fields.Many2one(
        related="company_id.prisma_credit_customer_template_id", readonly=False)
    prisma_credit_auto_continue = fields.Boolean(
        related="company_id.prisma_credit_auto_continue", readonly=False)
    prisma_credit_auto_release = fields.Boolean(
        related="company_id.prisma_credit_auto_release", readonly=False)
    prisma_credit_manager_self_approve = fields.Boolean(
        related="company_id.prisma_credit_manager_self_approve", readonly=False)
    prisma_credit_review_reminders = fields.Boolean(
        related="company_id.prisma_credit_review_reminders", readonly=False)
    prisma_credit_controller_id = fields.Many2one(
        related="company_id.prisma_credit_controller_id", readonly=False)

