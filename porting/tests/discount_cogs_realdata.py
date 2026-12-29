co = env['res.company'].browse(8)
env = env(context=dict(env.context, allowed_company_ids=[8]))
P = env['product.product'].with_company(co)
prod = P.search([('is_storable', '=', True), ('standard_price', '>', 0), ('company_id', 'in', [False, 8])], limit=50).filtered(
    lambda p: p.categ_id.with_company(co).property_valuation == 'real_time')[:1]
print('product', prod.display_name, 'cost', prod.standard_price, 'valuation', prod.categ_id.with_company(co).property_valuation)
partner = env['res.partner'].search([('customer_rank', '>', 0)], limit=1)
inv = env['account.move'].with_company(co).create({'move_type': 'out_invoice', 'partner_id': partner.id, 'company_id': 8,
    'invoice_line_ids': [(0, 0, {'product_id': prod.id, 'quantity': 2, 'price_unit': prod.standard_price * 2, 'discount': 10})]})
co.account_discount_expense_allocation_id = env['account.account'].with_company(co).search([('company_ids', 'in', 8), ('account_type', '=', 'expense')], limit=1)
inv.action_post()
for l in inv.line_ids:
    print('  %-10s %-45s D %9.2f C %9.2f' % (l.display_type, (l.account_id.code or '') + ' ' + l.account_id.name[:35], l.debit, l.credit))
print('cogs lines:', len(inv.line_ids.filtered(lambda l: l.display_type == 'cogs')), 'discount lines:', len(inv.line_ids.filtered(lambda l: l.display_type == 'discount')))
env.cr.rollback()
