import os
mods = sorted(d for d in os.listdir('/home/claude/liber') if os.path.isdir('/home/claude/liber/' + d) and not d.startswith('.'))
IMD = env['ir.model.data']
def xids(model):
    return IMD.search([('module', 'in', mods), ('model', '=', model)])
fails, counts = [], {}
def attempt(kind, name, fn):
    sp = env.cr.savepoint()
    try:
        fn(); counts[kind] = counts.get(kind, 0) + 1
    except Exception as e:
        fails.append((kind, name, type(e).__name__, str(e).replace('\n', ' ')[:200]))
    finally:
        sp.rollback(); sp.close()
# window actions
for d in xids('ir.actions.act_window'):
    a = env['ir.actions.act_window'].browse(d.res_id)
    def run(a=a):
        M = env[a.res_model]
        modes = [m.strip() for m in (a.view_mode or 'list').split(',')]
        M.get_views([(False, m) for m in modes if m not in ('qweb',)] + [(False, 'search')])
        from odoo.tools.safe_eval import safe_eval
        dom = safe_eval(a.domain or '[]', {'uid': env.uid, 'active_id': False, 'context_today': __import__('datetime').date.today, 'allowed_company_ids': env.companies.ids, 'datetime': __import__('odoo.tools.safe_eval', fromlist=['datetime']).datetime, 'context': {}}) if a.domain else []
        M.search_read(dom, limit=20)
    attempt('window action', d.module + '.' + d.name, run)
# menus
for d in xids('ir.ui.menu'):
    m = env['ir.ui.menu'].browse(d.res_id)
    attempt('menu', d.module + '.' + d.name, lambda m=m: (m.action and m.action.read(), m.complete_name))
# reports
for d in xids('ir.actions.report'):
    r = env['ir.actions.report'].browse(d.res_id)
    rec = env[r.model].search([], limit=1, order='id desc')
    if not rec:
        counts['report (no record)'] = counts.get('report (no record)', 0) + 1; continue
    def render(r=r, rec=rec):
        if r.report_type == 'qweb-pdf':
            r._render_qweb_html(r.report_name, rec.ids)   # same templates as the PDF, without wkhtmltopdf
        else:
            r._render(r.report_name, rec.ids)
    attempt('report', d.module + '.' + d.name, render)
# scheduled actions
for d in xids('ir.cron'):
    c = env['ir.cron'].browse(d.res_id)
    attempt('cron', d.module + '.' + d.name, lambda c=c: c.ir_actions_server_id.run())
print('SWEEP', counts)
for f in fails: print('FAIL', *f)
env.cr.rollback()
