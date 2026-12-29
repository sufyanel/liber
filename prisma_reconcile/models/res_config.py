from odoo import fields, models


class ResCompany(models.Model):
    _inherit = 'res.company'

    recon_adj_journal_id = fields.Many2one('account.journal', string='Reconciliation Adjustment Journal')
    recon_segregate = fields.Boolean(string='Reconciliation Approver Must Be Someone Else', default=True)
    recon_allowed_difference = fields.Float(string='Reconciliation Allowed Difference', default=0.01)


class ResConfigSettings(models.TransientModel):
    _inherit = 'res.config.settings'

    recon_adj_journal_id = fields.Many2one(related='company_id.recon_adj_journal_id', readonly=False,
                                           domain="[('type', '=', 'general'), ('company_id', '=', company_id)]")
    recon_segregate = fields.Boolean(related='company_id.recon_segregate', readonly=False)
    recon_allowed_difference = fields.Float(related='company_id.recon_allowed_difference', readonly=False)

    def action_recon_templates(self):
        return self.env['ir.actions.act_window']._for_xml_id('prisma_reconcile.action_recon_recipe_wizard')

    def action_recon_reasons(self):
        return self.env['ir.actions.act_window']._for_xml_id('prisma_reconcile.action_recon_reason')
