import traceback
MOD = 'compliance_governance_dashboard'
IMD = env['ir.model.data']
admin = env.ref('base.user_admin')
uenv = env(user=admin.id, context=dict(env.context, allowed_company_ids=admin.company_ids.ids))
res = {'views ok': 0, 'actions ok': 0}
fails = []
# 1. views (combined arch)
for x in IMD.search([('module', '=', MOD), ('model', '=', 'ir.ui.view')]):
    v = env['ir.ui.view'].browse(x.res_id)
    try:
        env[v.model].get_views([(v.id if not v.inherit_id else v.inherit_id.id, v.type)]); res['views ok'] += 1
    except Exception as e:
        fails.append(('view', x.name, str(e)[:300].replace('\n', ' ')))
# 2. server actions (as admin), each with a sample record of its model when it needs one
for x in IMD.search([('module', '=', MOD), ('model', '=', 'ir.actions.server')], order='name'):
    a = uenv['ir.actions.server'].browse(x.res_id)
    rec = uenv[a.model_id.model].search([], limit=1) if a.model_id.model in uenv else None
    ctx = {'active_model': a.model_id.model, 'active_id': rec.id if rec else False, 'active_ids': rec.ids if rec else []}
    sp = env.cr.savepoint()
    try:
        a.with_context(**ctx).run(); res['actions ok'] += 1
    except Exception as e:
        fails.append(('action', x.name, '%s: %s' % (type(e).__name__, str(e)[:300].replace('\n', ' '))))
    finally:
        sp.rollback(); sp.close()
# 3. crons
for x in IMD.search([('module', '=', MOD), ('model', '=', 'ir.cron')]):
    c = env['ir.cron'].browse(x.res_id)
    sp = env.cr.savepoint()
    try:
        c.ir_actions_server_id.run(); res['crons ok'] = res.get('crons ok', 0) + 1
    except Exception as e:
        fails.append(('cron', x.name, str(e)[:300]))
    finally:
        sp.rollback(); sp.close()
# 4. admin can read the dashboard models
for m in env['ir.model'].search([('model', 'like', 'x_compliance%')]).mapped('model'):
    try:
        uenv[m].search_read([], limit=1); res['models readable'] = res.get('models readable', 0) + 1
    except Exception as e:
        fails.append(('access', m, str(e)[:200]))
print('CGD', res)
for f in fails: print('CGDFAIL', *f)
env.cr.rollback()
