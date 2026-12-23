from odoo import fields, models


class ShopifyWorkflow(models.Model):
    _name = 'shopify.workflow'
    _description = 'Shopify Order Workflow'
    _order = 'name'

    name = fields.Char(required=True)
    active = fields.Boolean(default=True)
    company_id = fields.Many2one('res.company', required=True, default=lambda s: s.env.company)
    confirm_order = fields.Boolean('Confirm the order', default=True)
    create_invoice = fields.Boolean('Create the invoice', default=False)
    post_invoice = fields.Boolean('Post the invoice', default=False)
    register_payment = fields.Boolean('Register the payment of paid orders', default=False)
    send_invoice_email = fields.Boolean('Email the invoice to the customer',
                                        help='Sent once, right after the invoice is posted.')
    journal_id = fields.Many2one(
        'account.journal', 'Payment journal', check_company=True,
        domain="[('type', 'in', ('bank', 'cash', 'credit')), ('company_id', '=', company_id)]")
    sale_journal_id = fields.Many2one(
        'account.journal', 'Invoice journal', check_company=True,
        domain="[('type', '=', 'sale'), ('company_id', '=', company_id)]")

    _payment_needs_journal = models.Constraint(
        'CHECK(register_payment IS NOT TRUE OR journal_id IS NOT NULL)',
        'Choose a payment journal to register payments.')


class ShopifyGateway(models.Model):
    _name = 'shopify.gateway'
    _description = 'Shopify Payment Gateway'
    _order = 'store_id, name'

    store_id = fields.Many2one('shopify.store', required=True, ondelete='cascade', index=True)
    company_id = fields.Many2one(related='store_id.company_id', store=True)
    name = fields.Char('Gateway', required=True, help='As Shopify names it, for example shopify_payments, paypal, manual')
    workflow_id = fields.Many2one('shopify.workflow', check_company=True,
                                  help='Leave empty to use the store default workflow.')
    payment_term_id = fields.Many2one('account.payment.term', check_company=True)

    _store_name_unique = models.Constraint('unique(store_id, name)', 'This gateway is already listed.')
