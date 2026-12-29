p=env['res.partner'].create({'name':'ACME Test'})
t=env['product.template'].create({'name':'Bearing 6205','sale_ok':True,'list_price':10})
t.write({'product_template_sale_ids':[(0,0,{'partner_id':p.id,'asset_part_number':'ACME-6205'})]})
cp=env['customer.part.number'].search([('product_template_id','=',t.id)])
assert cp.asset_part_number=='ACME-6205' and cp.addition_date, cp.read()
so=env['sale.order'].create({'partner_id':p.id,'order_line':[(0,0,{'product_id':t.product_variant_id.id,'product_uom_qty':2})]})
assert cp.last_sale_order_number==so.name,(cp.last_sale_order_number,so.name)
line=so.order_line; line.compute_asset_part_number()
assert line.asset_part_number=='ACME-6205'
# views render
for v in ['sale.view_order_form','product.product_template_form_view']:
    env[env.ref(v).model].get_views([(env.ref(v).id,'form')])
env['customer.part.number'].get_views([(False,'list'),(False,'search')])
# multi-create of lines in one call
so2=env['sale.order'].create({'partner_id':p.id,'order_line':[(0,0,{'product_id':t.product_variant_id.id}),(0,0,{'product_id':t.product_variant_id.id})]})
assert cp.last_sale_order_number==so2.name
# internal user access
u=env['res.users'].create({'name':'U','login':'u_t','group_ids':[(6,0,[env.ref('base.group_user').id,env.ref('sales_team.group_sale_salesman').id])]})
env['customer.part.number'].with_user(u).search([]).read(['asset_part_number'])
print('PASS asset_number_customization')
env.cr.rollback()
