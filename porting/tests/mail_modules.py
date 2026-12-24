c1=env.company; c2=env['res.company'].create({'name':'Second Co'})
s1=env['ir.mail_server'].create({'name':'S1','smtp_host':'a','company_id':c1.id}); s2=env['ir.mail_server'].create({'name':'S2','smtp_host':'b','company_id':c2.id})
u=env['res.users'].create({'name':'MCU','login':'mcu','company_id':c1.id,'company_ids':[(6,0,[c1.id])],'group_ids':[(6,0,[env.ref('base.group_system').id])]})
vis=env['ir.mail_server'].with_user(u).search([('id','in',(s1|s2).ids)])
assert vis==s1, vis
env['res.config.settings'].get_views([(False,'form')])
assert env['ir.config_parameter'].get_str('mail.batch_size')=='40'
assert env.ref('mail.ir_cron_mail_scheduler_action').interval_number==5
env['crm.team'].get_views([(False,'form')])
print('PASS mail modules')
env.cr.rollback()
