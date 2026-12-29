from odoo import fields, models


class BudgetAnalytic(models.Model):
    _name = 'budget.analytic'
    _description = 'Budget (stub)'

    name = fields.Char(required=True)
    date_from = fields.Date(required=True)
    date_to = fields.Date(required=True)
    state = fields.Selection([('draft', 'Draft'), ('confirmed', 'Open'), ('revised', 'Revised'),
                              ('done', 'Done'), ('canceled', 'Canceled')], default='draft', required=True)
    budget_type = fields.Selection([('revenue', 'Revenue'), ('expense', 'Expense'), ('both', 'Both')],
                                   default='expense', required=True)
    company_id = fields.Many2one('res.company', default=lambda self: self.env.company)
    budget_line_ids = fields.One2many('budget.line', 'budget_analytic_id')


class BudgetLine(models.Model):
    _name = 'budget.line'
    _inherit = 'analytic.plan.fields.mixin'
    _description = 'Budget Line (stub)'

    budget_analytic_id = fields.Many2one('budget.analytic', required=True, ondelete='cascade')
    sequence = fields.Integer(default=10)
    date_from = fields.Date(related='budget_analytic_id.date_from', store=True)
    date_to = fields.Date(related='budget_analytic_id.date_to', store=True)
    budget_analytic_state = fields.Selection(related='budget_analytic_id.state', store=True)
    budget_amount = fields.Monetary()
    achieved_amount = fields.Monetary()
    currency_id = fields.Many2one(related='company_id.currency_id')
    company_id = fields.Many2one(related='budget_analytic_id.company_id', store=True)


class AccountMove(models.Model):
    _inherit = 'account.move'

    budget_analytic_ids = fields.Many2many('budget.analytic', compute='_compute_budget_analytic_ids')

    def _compute_budget_analytic_ids(self):
        self.budget_analytic_ids = False

    def action_open_budget(self):
        return False


class AccountAnalyticAccount(models.Model):
    _inherit = 'account.analytic.account'

    budget_line_ids = fields.One2many('budget.line', 'account_id')
