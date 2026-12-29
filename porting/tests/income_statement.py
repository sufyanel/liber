import datetime
today=datetime.date.today()
P=env['res.partner'].create({'name':'IS cust'}); V=env['res.partner'].create({'name':'IS vend'})
prod=env['product.product'].create({'name':'IS prod','list_price':100,'standard_price':40})
inv=env['account.move'].create({'move_type':'out_invoice','partner_id':P.id,'invoice_date':today,'invoice_line_ids':[(0,0,{'product_id':prod.id,'price_unit':1000})]}); inv.action_post()
bill=env['account.move'].create({'move_type':'in_invoice','partner_id':V.id,'invoice_date':today,'invoice_line_ids':[(0,0,{'product_id':prod.id,'price_unit':300})]}); bill.action_post()
def run(xid, rec):
    a=env.ref('axiom_income_statement.'+xid)
    return a.with_context(active_model=a.model_id.model,active_id=rec.id,active_ids=rec.ids).run()
D=env['x_isr_dashboard']
d=D.search([],limit=1) or D.create({'x_name':'Test IS','x_company_id':env.company.id,'x_year':today.year})
print('dashboards', D.search_count([]), 'lines', len(d.x_line_ids))
if not d.x_line_ids: run('action_isr_seed', d)
print('lines after seed', len(d.x_line_ids))
run('action_isr_refresh', d)
print('periods', len(d.x_period_ids), 'refreshed', d.x_refreshed, 'missing accts', len(d.x_missing_account_ids))
rev=[l for l in d.x_line_ids if l.x_key=='sales_revenue'] if 'x_key' in d.x_line_ids._fields else []
amts=env['x_isr_amount'].search([('x_dashboard_id','=',d.id)]) if 'x_isr_amount' in env else None
print('amount records', len(amts) if amts is not None else 'n/a')
r=run('action_isr_export', d); print('export', r and r.get('type'), r and r.get('url'))
run('action_isr_mapping_seed', d)
print('mappings', env['x_isr_mapping'].search_count([]))
run('action_isr_open_mapping', d); run('action_isr_open_budget', d)
try:
    run('action_isr_import_old', d)
except Exception as e: print('import_old ->', type(e).__name__, str(e)[:90])
env.ref('axiom_income_statement.cron_isr_refresh').ir_actions_server_id.run()
for m in ['x_isr_dashboard','x_isr_budget','x_isr_mapping']:
    if m in env: env[m].get_views([(False,'list'),(False,'form')])
w=env['x_isr_report'].create({'x_year':today.year,'x_company_ids':[(6,0,[env.company.id])]})
if w:
    r=run('action_isr_report_download', w); print('legacy report', r and r.get('url'))
inc=inv.invoice_line_ids.account_id
m=env['x_isr_mapping'].search([('x_company_id','=',env.company.id),('x_row_key','=','sales_revenue')])
(m.write({'x_account_ids':[(6,0,inc.ids)]}) if m else env['x_isr_mapping'].create({'x_company_id':env.company.id,'x_row_key':'sales_revenue','x_account_ids':[(6,0,inc.ids)]}))
run('action_isr_refresh', d)
v=env['x_isr_value'].search([('x_dashboard_id','=',d.id),('x_period_id.x_code','=','Q%d' % ((today.month-1)//3+1))])
rev=sum(v.filtered(lambda r: r.x_line_id.x_is_revenue).mapped('x_amount')); print('current quarter revenue on dashboard:', rev)
assert abs(rev-1000)<0.01, rev
w2=env['x_isr_report'].create({'x_year':today.year,'x_company_ids':[(6,0,[env.company.id])],'x_report_mode':'quarterly'})
r=env.ref('axiom_income_statement.action_isr_report_download').with_context(active_model='x_isr_report',active_id=w2.id,active_ids=w2.ids).run(); print('quarterly report', r and r.get('url'))
print('PASS income_statement')
env.cr.commit()
