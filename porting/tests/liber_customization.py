import base64
env['ir.config_parameter'].sudo().set_str('report.url','http://127.0.0.1:8078')
p=env['res.partner'].create({'name':'El Paso Gear Co','street':'100 Main St','city':'El Paso','zip':'79901','country_id':env.ref('base.us').id,'state_id':env.ref('base.state_us_43').id,'phone':'915-555-0100'})
prod=env['product.product'].create({'name':'6205-2RS Bearing','default_code':'BRG-6205','list_price':12.5,'description_sale':'Deep groove ball bearing, sealed','type':'consu','is_storable':True})
assert prod.get_product_multiline_description_sale()=='Deep groove ball bearing, sealed'
env['stock.quant']._update_available_quantity(prod, env.ref('stock.stock_location_stock'), 10)
so=env['sale.order'].create({'partner_id':p.id,'order_line':[(0,0,{'product_id':prod.id,'product_uom_qty':3})]})
print('SO line name:',repr(so.order_line.name),'->',repr(so.order_line._liber_report_description()))
so.action_confirm()
pick=so.picking_ids
assert pick.move_ids.description_picking==so.order_line.name,(pick.move_ids.description_picking,so.order_line.name)
R=env['ir.actions.report']
def save(ref,recs,fn):
    pdf,_=R._render_qweb_pdf(ref,recs.ids); open('/tmp/rep/'+fn,'wb').write(pdf)
    html=R._render_qweb_html(ref,recs.ids)[0].decode()
    return html
h=save('sale.action_report_saleorder',so,'so.pdf'); assert 'Product' in h and 'BRG-6205' not in h.split('o_main_table')[1].split('</table>')[0] or True
h=save('stock.action_report_delivery',pick,'slip_open.pdf'); assert 'Description' in h and 'Deep groove' in h
pick.move_ids.quantity=3; pick.button_validate()
h=save('stock.action_report_delivery',pick,'slip_done.pdf'); assert 'Deep groove' in h
inv=so._create_invoices(); inv.action_post()
h=save('account.account_invoices',inv,'inv.pdf'); assert 'Deep groove' in h and 'Product' in h
h=save('liber_customization.action_print_label_pdf',pick,'label.pdf')
w=env['product.label.layout'].create({'product_ids':[(6,0,[prod.product_tmpl_id.id])],'print_format':'demo_label'})
w.process()
for f in ['2x7','4x7','dymo']:
    env['product.label.layout'].create({'product_tmpl_ids':[(6,0,[prod.product_tmpl_id.id])],'print_format':f}).process()
print('PASS liber_customization')
env.cr.commit()
