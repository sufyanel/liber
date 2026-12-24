import datetime
today = datetime.date.today()
co = env.company
Y = today.year
P = env['res.partner'].create({'name': 'IC Customer A'})
P2 = env['res.partner'].create({'name': 'IC Customer B'})
prod = env['product.product'].create({'name': 'IC prod', 'list_price': 100, 'type': 'service'})


def inv(partner, day, amount, mtype='out_invoice'):
    m = env['account.move'].create({'move_type': mtype, 'partner_id': partner.id, 'invoice_date': day,
                                    'invoice_line_ids': [(0, 0, {'product_id': prod.id, 'price_unit': amount, 'tax_ids': [(6, 0, [])]})]})
    m.action_post()
    return m


inv(P, datetime.date(Y - 1, 3, 10), 500)
inv(P, datetime.date(Y, 3, 10), 1000)
inv(P2, datetime.date(Y, 5, 5), 250)
inv(P2, datetime.date(Y, 6, 5), 50, 'out_refund')

# --- budgets the way the Odoo 20 upgrade left them on Liber: customer analytic accounts in a
#     second analytic plan, i.e. a dynamic x_plan<N>_id column on budget.line, not account_id
plan = env['account.analytic.plan'].create({'name': 'Budget Accounts'})
col = plan._column_name()
print('budget plan column:', col, '| analytic columns on budget.line:',
      env['ir.model.fields'].search([('model', '=', 'budget.line'), ('relation', '=', 'account.analytic.account')]).mapped('name'))
aa = env['account.analytic.account'].create({'name': 'IC Customer A', 'plan_id': plan.id, 'partner_id': P.id, 'company_id': co.id})
proj = env['account.analytic.plan'].search([('id', '!=', plan.id)], limit=1)
aa2 = env['account.analytic.account'].create({'name': 'IC Customer B', 'plan_id': proj.id, 'partner_id': P2.id, 'company_id': co.id})
B = env['budget.analytic']
b1 = B.create({'name': 'Sales Budget %d' % (Y + 1), 'date_from': datetime.date(Y + 1, 1, 1), 'date_to': datetime.date(Y + 1, 12, 31),
               'budget_type': 'both', 'state': 'confirmed'})
env['budget.line'].create({'budget_analytic_id': b1.id, col: aa.id, 'budget_amount': 36500})
fname = proj._column_name()
env['budget.line'].create({'budget_analytic_id': b1.id, fname: aa2.id, 'budget_amount': 3650})
# must be ignored: draft budget, and an expense budget
b2 = B.create({'name': 'Draft', 'date_from': datetime.date(Y + 1, 1, 1), 'date_to': datetime.date(Y + 1, 12, 31), 'budget_type': 'revenue', 'state': 'draft'})
env['budget.line'].create({'budget_analytic_id': b2.id, col: aa.id, 'budget_amount': 99999})
b3 = B.create({'name': 'Costs', 'date_from': datetime.date(Y + 1, 1, 1), 'date_to': datetime.date(Y + 1, 12, 31), 'budget_type': 'expense', 'state': 'confirmed'})
env['budget.line'].create({'budget_analytic_id': b3.id, col: aa.id, 'budget_amount': 77777})


def run(xid, rec, **ctx):
    a = env.ref('axiom_invoice_comparison.' + xid)
    return a.with_context(active_model=rec._name, active_id=rec.id, active_ids=rec.ids, **ctx).run()


D = env['x_invcmp_dashboard']
d = D.create({'x_name': 'IC test', 'x_company_id': co.id, 'x_year': Y, 'x_years_count': 2, 'x_use_budget': False,
              'x_include_refunds': True, 'x_rollup_parents': True, 'x_exclude_group': False})
run('action_invcmp_refresh', d)
print('periods', len(d.x_period_ids), 'customers', len(d.x_customer_ids))
fy = d.x_period_ids.filtered(lambda p: p.x_code == 'FY')
print('FY invoiced', fy.x_invoiced, 'prev', fy.x_prev_total, 'customers', fy.x_customers, 'new', fy.x_new_customers)
assert abs(fy.x_invoiced - 1200) < 0.01, fy.x_invoiced          # 1000 + 250 - 50 refund
assert abs(fy.x_prev_total - 500) < 0.01, fy.x_prev_total
ca = d.x_customer_ids.filtered(lambda c: c.x_partner_id == P)
assert abs(ca.x_total - 1000) < 0.01 and abs(ca.x_prev_total - 500) < 0.01, (ca.x_total, ca.x_prev_total)
mar = ca.x_cell_ids.filtered(lambda c: c.x_year == Y and c.x_month == 3)
assert abs(mar.x_invoiced - 1000) < 0.01, mar.x_invoiced

# --- next year with budget: every month is still to come, so the budget is the figure
d2 = D.create({'x_name': 'IC budget', 'x_company_id': co.id, 'x_year': Y + 1, 'x_years_count': 2, 'x_use_budget': True,
               'x_include_refunds': True, 'x_rollup_parents': True, 'x_exclude_group': False})
run('action_invcmp_refresh', d2)
fy2 = d2.x_period_ids.filtered(lambda p: p.x_code == 'FY')
print('FY%d budget' % (Y + 1), round(fy2.x_budget, 2), 'total', round(fy2.x_total, 2))
assert abs(fy2.x_budget - 40150) < 0.5, fy2.x_budget               # 36500 + 3650, draft/expense ignored
ca2 = d2.x_customer_ids.filtered(lambda c: c.x_partner_id == P)
jan = ca2.x_cell_ids.filtered(lambda c: c.x_year == Y + 1 and c.x_month == 1)
assert abs(jan.x_budget - 3100) < 0.5, jan.x_budget                 # 36500/365*31
shares = env['x_invcmp_budget'].search([('x_dashboard_id', '=', d2.id)])
print('budget shares', len(shares), shares[:1].x_name, shares[:1].x_budget_id.name, shares[:1].x_analytic_id.name)
assert shares and all(s.x_budget_id == b1 for s in shares)
assert set(shares.mapped('x_analytic_id').ids) == {aa.id, aa2.id}

# --- drill-downs (row buttons and dashboard drill)
r = run('action_invcmp_refresh', jan, invcmp_open='budget'); print('drill budget ->', r and r.get('res_model'), r and len(r.get('domain') or []))
r = run('action_invcmp_refresh', mar, invcmp_open='invoices'); print('drill invoiced ->', r and r.get('res_model'))
r = run('action_invcmp_refresh', ca, invcmp_open='invoices', invcmp_year=Y); print('drill customer ->', r and r.get('res_model'))
r = run('action_invcmp_refresh', d, invcmp_drill={'kind': 'invoices', 'years': [Y], 'months': [3], 'customer_ids': ca.ids, 'title': 't'})
print('dashboard drill ->', r and r.get('res_model'))
r = env['account.move'].search(r['domain']) if r and r.get('res_model') == 'account.move' else None
print('drill records', r and len(r)); assert r and len(r) == 1

# --- export, legacy report, upgrade refresh, setup, views
r = run('action_invcmp_export', d2); print('export', r and r.get('url'))
att = env['ir.attachment'].browse(int(r['url'].split('/')[3].split('?')[0]))
assert b'Workbook' in bytes(att.raw)
for kind in ('yearly', 'monthly'):
    w = env['x_invcmp_report'].create({'x_name': 'legacy', 'x_report_type': kind, 'x_years_count': '2', 'x_month': '3',
                                       'x_company_ids': [(6, 0, [co.id])]})
    r = run('action_invcmp_report_download', w); print('legacy', kind, r and r.get('url'))
env.ref('axiom_invoice_comparison.cron_invcmp_refresh').ir_actions_server_id.run()
for m in ['x_invcmp_dashboard', 'x_invcmp_period', 'x_invcmp_customer', 'x_invcmp_cell', 'x_invcmp_budget', 'x_invcmp_report']:
    env[m].get_views([(False, 'list'), (False, 'form')])
env['res.partner'].get_views([(False, 'form')])
env.ref('axiom_invoice_comparison.action_invcmp_customer_budgets').read()
print('PASS invoice_comparison')
env.cr.commit()
