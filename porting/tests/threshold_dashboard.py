import datetime
prod=env['product.product'].create({'name':'Dash prod','list_price':100})
cust=env['res.partner'].create({'name':'Dash cust'})
inv=env['account.move'].create({'move_type':'out_invoice','partner_id':cust.id,'invoice_date':datetime.date.today(),'invoice_line_ids':[(0,0,{'product_id':prod.id,'price_unit':1000})]}); inv.action_post()
d=env['x_threshold_dashboard'].create({'x_name':'Test dash','x_company_id':env.company.id,'x_year':str(datetime.date.today().year) if env['x_threshold_dashboard']._fields['x_year'].type!='integer' else datetime.date.today().year})
env.ref('threshold_report_dashboard.action_dashboard_refresh').with_context(active_model='x_threshold_dashboard',active_id=d.id,active_ids=d.ids).run()
print('periods', len(d.x_period_ids), 'refreshed', d.x_refreshed)
p=d.x_period_ids.sorted('x_sequence')[:1]
print('first period', p.x_name, 'net profit', p.x_net_profit, 'threshold', p.x_threshold)
env.ref('threshold_report_dashboard.cron_dashboard_refresh').method_direct_trigger()
print('PASS threshold_dashboard'); env.cr.commit()
