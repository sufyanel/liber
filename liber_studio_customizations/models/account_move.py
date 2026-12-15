from odoo import _, fields, models
from odoo.exceptions import UserError


class AccountMove(models.Model):
    _inherit = 'account.move'

    # Studio fields (17.0), same columns
    x_studio_datetime_field_6n3_1j9ce2dr9 = fields.Datetime(string='New Datetime')
    x_studio_restocking_fee_ = fields.Float(
        string='Restocking Fee %',
        help='Percentage charged on the selected credit note lines when you click Restocking Fee.')

    def action_liber_restocking_fee(self):
        """Restocking Fee button on customer and vendor credit notes (was a Studio server action).

        Adds one "Restocking Fee (x%)" line computed on the lines ticked "Include in Restocking Fee?".
        Running it again replaces the previous fee line. Customer credit notes get a negative line (the fee
        reduces the refund), vendor credit notes a positive one."""
        for move in self:
            if move.move_type not in ('out_refund', 'in_refund'):
                raise UserError(_('The restocking fee can only be added to customer or vendor credit notes.'))
            if move.state != 'draft':
                raise UserError(_('Reset the credit note to draft before adding a restocking fee.'))
            percent = move.x_studio_restocking_fee_ or 0.0
            if percent <= 0:
                raise UserError(_('Enter the Restocking Fee % on the credit note first.'))
            product = move._liber_restocking_fee_product()
            fee_lines = move.invoice_line_ids.filtered(
                lambda l: l.product_id == product or 'restocking fee' in (l.name or '').lower())
            selected = move.invoice_line_ids.filtered(
                lambda l: l.display_type == 'product' and l.x_studio_include_in_restocking_fee_) - fee_lines
            if not selected:
                raise UserError(_('Tick "Include in Restocking Fee?" on the lines the fee applies to.'))
            amount = move.currency_id.round(sum(selected.mapped('price_subtotal')) * percent / 100.0)
            account = (product.property_account_income_id if move.move_type == 'out_refund'
                       else product.property_account_expense_id)
            line_vals = {
                'product_id': product.id,
                'name': _('Restocking Fee (%s%%)', percent),
                'quantity': 1,
                'price_unit': -amount if move.move_type == 'out_refund' else amount,
                'tax_ids': [(5, 0, 0)],
                'x_studio_include_in_restocking_fee_': False,
            }
            if account:
                line_vals['account_id'] = account.id
            move.write({'invoice_line_ids': [(2, l.id) for l in fee_lines] + [(0, 0, line_vals)]})
        return True

    def _liber_restocking_fee_product(self):
        self.ensure_one()
        Product = self.env['product.product'].with_company(self.company_id)
        product = Product.search([('name', '=', 'Restocking Fee'), ('type', '=', 'service'),
                                  ('company_id', 'in', [self.company_id.id, False])], limit=1)
        if not product:
            product = Product.create({
                'name': 'Restocking Fee',
                'type': 'service',
                'company_id': self.company_id.id,
                'sale_ok': True,
                'purchase_ok': True,
                'taxes_id': [(5, 0, 0)],
                'supplier_taxes_id': [(5, 0, 0)],
            })
        return product


class AccountMoveLine(models.Model):
    _inherit = 'account.move.line'

    x_studio_date_field_23r_1j3j8p59e = fields.Date(string='New Date')
    # Three Studio check boxes exist; only "Include in Restocking Fee?" (with the trailing underscore) is shown
    # on the credit note lines and drives the fee. The other two are kept for their history.
    x_studio_include_in_restocking_fee = fields.Boolean(string='New CheckBox')
    x_studio_include_in_restocking_fee_ = fields.Boolean(string='Include in Restocking Fee?')
    x_studio_include_in_restocking_fee_1 = fields.Boolean(string='Include in Restocking Fee? (unused)')
