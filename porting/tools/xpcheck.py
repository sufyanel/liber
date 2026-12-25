# Run in odoo shell: checks every inheritance spec of the given modules against the parent's
# combined arch in THIS database (Odoo 20 core). Usage: XP_MODS=mod1,mod2 sh20.sh DB xpcheck.py
import os
from lxml import etree
from odoo.tools.template_inheritance import locate_node

ROOT = '/home/claude/port20/liber'
mods = os.environ.get('XP_MODS', '').split(',')
ours = set(mods)
View = env['ir.ui.view'].with_context(active_test=False)
cache = {}


def parent_arch(xid):
    if xid not in cache:
        rec = env.ref(xid, raise_if_not_found=False)
        if not rec or rec._name != 'ir.ui.view':
            cache[xid] = None
        else:
            try:
                a = rec._get_combined_arch()
                cache[xid] = a if isinstance(a, etree._Element) else etree.fromstring(a)
            except Exception as e:
                cache[xid] = e
    return cache[xid]


problems = 0
checked = 0
for m in mods:
    for d, _, fs in os.walk(os.path.join(ROOT, m)):
        for f in sorted(fs):
            if not f.endswith('.xml'):
                continue
            p = os.path.join(d, f)
            try:
                tree = etree.parse(p)
            except Exception as e:
                print('XMLERR', p, e)
                continue
            items = []
            for t in tree.iter('template'):
                if t.get('inherit_id'):
                    items.append((t.get('id'), t.get('inherit_id'), list(t)))
            for r in tree.iter('record'):
                if r.get('model') != 'ir.ui.view':
                    continue
                inh = r.find("field[@name='inherit_id']")
                arch = r.find("field[@name='arch']")
                if inh is not None and inh.get('ref') and arch is not None:
                    specs = list(arch)
                    if len(specs) == 1 and specs[0].tag == 'data':
                        specs = list(specs[0])
                    items.append((r.get('id'), inh.get('ref'), specs))
            if os.environ.get('XP_DEBUG'): print('ITEMS', p, len(items))
            for vid, parent, specs in items:
                pmod = parent.split('.')[0] if '.' in parent else m
                if pmod in ours or '.' not in parent:
                    continue
                arch = parent_arch(parent)
                rel = p.replace(ROOT + '/', '')
                if arch is None:
                    problems += 1
                    print('MISSING-PARENT %-55s %s -> %s' % (rel, vid, parent))
                    continue
                if isinstance(arch, Exception):
                    print('PARENT-ERR', parent, arch)
                    continue
                if len(specs) == 1 and specs[0].tag == 'data':
                    specs = list(specs[0])
                for spec in specs:
                    if not isinstance(spec.tag, str):
                        continue
                    checked += 1
                    try:
                        node = locate_node(arch, spec)
                    except Exception as e:
                        node = None
                    if node is None:
                        problems += 1
                        desc = spec.get('expr') or etree.tostring(spec, encoding='unicode').split('>')[0][:120]
                        print('NOT-FOUND      %-55s %s -> %s :: %s' % (rel, vid, parent, desc))
print('checked', checked, 'specs; problems', problems)
