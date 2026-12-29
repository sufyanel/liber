from odoo import fields, models


class ColdCustomerWizard(models.TransientModel):
    _name = 'cold.customer.wizard'
    _description = 'Cold Customer Date Range Wizard'

    date_from = fields.Date(string='Date From', required=True)
    date_to = fields.Date(string='Date To', required=True)

    def action_show_cold_customers(self):
        """Customers with no posted customer invoice / credit note in the chosen range (any range; the
        stored Cold Customer flag uses the configured rolling window)."""
        self.ensure_one()
        return {
            'name': 'Cold Customers %s – %s' % (self.date_from, self.date_to),
            'type': 'ir.actions.act_window',
            'res_model': 'res.partner',
            'view_mode': 'list,form',
            'domain': self.env['res.partner']._cold_customer_domain(self.date_from, self.date_to),
        }
