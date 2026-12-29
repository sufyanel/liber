# Find every QWeb template that Odoo 20 cannot compile, per website, and show the failing element.
# Odoo.sh (staging) > Shell:   odoo-bin shell -d <database> < porting/tools/qweb_check.py
# Read-only: everything is rolled back.
import re

Q = env['ir.qweb']
View = env['ir.ui.view']
views = View.search([('type', '=', 'qweb')])
sites = env['website'].search([]) if 'website' in env else env['ir.ui.view'].browse()
found = {}
checked = 0
for site in [False] + list(sites):
    wid = site.id if site else False
    q = Q.with_context(website_id=wid, lang='en_US')
    for v in views:
        if (v.website_id.id or False) not in (False, wid):
            continue
        try:
            q._compile(v.id)
            checked += 1
        except Exception as e:
            text = str(e)
            key = (v.key or v.name, text.split('\n')[0][:80])
            if key in found:
                continue
            element = re.search(r'Element: (.*)', text)
            template = re.search(r'Template: (\S+)', text)
            found[key] = (wid, v.id, template and template.group(1), element and element.group(1)[:600], text.split('\n')[0][:200])
print('QWEB CHECK: %d templates compiled, %d problems' % (checked, len(found)))
for (name, _), (wid, vid, tmpl, element, first) in found.items():
    print('---\nwebsite %s  view %s  %s\n  error:    %s\n  template: %s\n  element:  %s' % (wid, vid, name, first, tmpl, element))
env.cr.rollback()
