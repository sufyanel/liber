import datetime
Company=env['res.company']
src=env.company; rep=Company.create({'name':'RBC Test LLC','currency_id':src.currency_id.id})
env.user.write({'company_ids':[(4,rep.id)]})
env['account.chart.template'].try_loading('generic_coa', rep, install_demo=False) if not env['account.account'].search_count([('company_ids','in',rep.id)]) else None
pay_src=env['account.account'].search([('company_ids','in',src.id),('account_type','=','liability_payable')],limit=1)
pay_rep=env['account.account'].with_company(rep).search([('company_ids','in',rep.id),('account_type','=','liability_payable')],limit=1)
assert pay_src and pay_rep
prod=env['product.product'].create({'name':'Bearing AP','type':'consu','standard_price':10})
vendor=env['res.partner'].create({'name':'Vendor AP'})
for amt in (100,250):
    b=env['account.move'].create({'move_type':'in_invoice','partner_id':vendor.id,'invoice_date':datetime.date.today(),'invoice_line_ids':[(0,0,{'product_id':prod.id,'price_unit':amt,'quantity':1})]}); b.action_post()
rule=env['x_threshold_ap_rule'].create({'x_name':'Test rule','x_company_id':rep.id,'x_source_company_id':src.id,'x_payable_account_ids':[(6,0,pay_src.ids)],'x_own_account_ids':[(6,0,pay_rep.ids)]})
res=env.ref('threshold_report_ap_import.action_ap_open_preview').with_context(active_model='x_threshold_ap_rule',active_id=rule.id,active_ids=rule.ids).run()
pv=env['x_threshold_ap_preview'].browse(res['res_id'])
print('preview computed:', pv.x_computed, 'opening', pv.x_opening_total, 'closing', pv.x_closing_total, 'change', pv.x_change, 'lines', len(pv.x_line_ids))
print('summary snippet:', (pv.x_summary or '')[:200])
w=env['threshold.report.wizard'].create({'company_id':rep.id,'duration':'year','year':str(datetime.date.today().year)})
r=env.ref('threshold_report_ap_import.action_ap_print_report').with_context(active_model='threshold.report.wizard',active_id=w.id,active_ids=w.ids).run()
print('print result', r and r.get('type'), r and r.get('url','')[:40])
for m in ['x_threshold_ap_rule','x_threshold_ap_preview','x_threshold_ap_preview_line']:
    env[m].get_views([(False,'list'),(False,'form'),(False,'search')])
print('PASS ap_import')
env.cr.rollback()
