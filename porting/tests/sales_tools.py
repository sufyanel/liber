import datetime
from dateutil.relativedelta import relativedelta
today = datetime.date.today()
P = env['res.partner']
cold_co = P.create({'name': 'Cold Co', 'customer_rank': 1, 'is_company': True})
warm_co = P.create({'name': 'Warm Co', 'customer_rank': 1, 'is_company': True})
warm_contact = P.create({'name': 'Jane at Warm Co', 'parent_id': warm_co.id, 'customer_rank': 1})
old_co = P.create({'name': 'Old Co', 'customer_rank': 1, 'is_company': True})
vendor = P.create({'name': 'Vendor Only'})
prod = env['product.product'].create({'name': 'Belt', 'list_price': 5})
mk = lambda: env['sale.order'].create({'partner_id': warm_co.id, 'order_line': [(0, 0, {'product_id': prod.id})]})

# multi confirm / cancel buttons + the Actions entries that replace bulk_sales_order_confirmation
s3, s4 = mk(), mk(); (s3 | s4).action_multi_confirm(); assert set((s3 | s4).mapped('state')) == {'sale'}
s5 = mk(); s5.action_multi_cancel(); assert s5.state == 'cancel'
s6, s7 = mk(), mk(); s7.action_confirm()
env.ref('multiple_order_confirm.action_sale_multi_confirm').with_context(active_model='sale.order', active_ids=(s6 | s7).ids).run()
assert s6.state == 'sale' and s7.state == 'sale'   # already confirmed order skipped, no error
po = env['purchase.order'].create({'partner_id': vendor.id, 'order_line': [(0, 0, {'product_id': prod.id, 'product_qty': 1, 'price_unit': 1})]})
env.ref('multiple_order_confirm.action_purchase_multi_confirm').with_context(active_model='purchase.order', active_ids=po.ids).run()
assert po.state == 'purchase', po.state
assert 'bulk_sales_order_confirmation' not in env.registry._init_modules
for vref in ['sale.view_quotation_tree_with_onboarding', 'purchase.purchase_order_kpis_tree']:
    r = env.ref(vref); env[r.model].get_views([(r.id, 'list')])

def invoice(partner, day):
    m = env['account.move'].create({'move_type': 'out_invoice', 'partner_id': partner.id, 'invoice_date': day,
                                    'invoice_line_ids': [(0, 0, {'product_id': prod.id, 'price_unit': 5})]})
    m.action_post()
invoice(warm_contact, today - relativedelta(days=3))      # invoiced to a contact of Warm Co
invoice(old_co, today - relativedelta(months=20))         # only an old invoice

# one field, stored
f = P._fields['is_cold_customer']
assert f.store and f.compute is None, (f.store, f.compute)
# scheduled action: rolling 12-month window
env['ir.config_parameter'].set_str('cold_customer_window_months', '12')
warm_co.is_cold_customer = True                          # stale flag must be cleared
P._cron_mark_cold_customers()
flags = {p.name: p.is_cold_customer for p in (cold_co | warm_co | warm_contact | old_co | vendor)}
print('flags', flags)
assert flags == {'Cold Co': True, 'Warm Co': False, 'Jane at Warm Co': False, 'Old Co': True, 'Vendor Only': False}, flags
# window 0 -> the fixed dates
env['ir.config_parameter'].set_str('cold_customer_window_months', '0')
env['ir.config_parameter'].set_str('cold_customer_start_date', str(today - relativedelta(months=24)))
env['ir.config_parameter'].set_str('cold_customer_end_date', str(today))
P._cron_mark_cold_customers()
assert not old_co.is_cold_customer and cold_co.is_cold_customer
# date-range report: any range, customers only, company level
w = env['cold.customer.wizard'].create({'date_from': today - relativedelta(days=5), 'date_to': today})
a = w.action_show_cold_customers()
cold = P.search(a['domain'])
assert cold_co in cold and old_co in cold and warm_co not in cold and warm_contact not in cold and vendor not in cold, cold.mapped('name')
# filter used in Contacts
assert cold_co in P.search([('is_cold_customer', '=', True)])
P.get_views([(False, 'search'), (False, 'form')])
assert 'model._cron_mark_cold_customers()' in env.ref('cold_customer_auto_tracker.ir_cron_mark_cold_customers').code
print('PASS sales_tools')
env.cr.rollback()
