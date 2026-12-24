"""Convert a 17.0 security/ir.model.access.csv into the Odoo 20 security/ir.access.csv format.
17: id,name,model_id:id,group_id:id,perm_read,perm_write,perm_create,perm_unlink   (empty group = everyone)
20: id,name,model_id,group_id/id,operation,domain   (model_id = model name; empty group = restriction, so
    a 17 group-less ACL becomes a grant to base.group_everyone)"""
import csv, sys, os, re
EMPTY_GROUP = 'base.group_user'  # 17 group-less ACL on back-office models -> internal users

def model_name(xmlid, module_dir):
    x = xmlid.split('.')[-1]
    assert x.startswith('model_'), xmlid
    raw = x[len('model_'):]
    # recover dotted name from the module's python/_name declarations
    names = set()
    for root, _, files in os.walk(module_dir):
        for f in files:
            if f.endswith('.py'):
                names |= set(re.findall(r"_name\s*=\s*['\"]([\w.]+)['\"]", open(os.path.join(root, f)).read()))
    for n in names:
        if n.replace('.', '_') == raw:
            return n
    return None

def convert(module_dir, known=None):
    src = os.path.join(module_dir, 'security', 'ir.model.access.csv')
    rows = list(csv.DictReader(open(src)))
    out = []
    for r in rows:
        mid = r.get('model_id:id') or r.get('model_id/id')
        raw = mid.split('.')[-1]
        m = model_name(mid, module_dir) or (known or {}).get(raw) or (raw[len('model_'):] if raw.startswith('model_x_') else None)
        if not m:
            raise SystemExit(f'cannot resolve model for {mid} in {module_dir}')
        g = (r.get('group_id:id') or r.get('group_id/id') or '').strip()
        ops = ''.join(c for c, k in (('c', 'perm_create'), ('r', 'perm_read'), ('u', 'perm_write'), ('d', 'perm_unlink')) if r.get(k, '0').strip() == '1')
        if not ops:
            continue
        out.append([r['id'], r['name'], m, g or EMPTY_GROUP, ops, ''])
    dst = os.path.join(module_dir, 'security', 'ir.access.csv')
    with open(dst, 'w', newline='') as f:
        w = csv.writer(f); w.writerow(['id', 'name', 'model_id', 'group_id/id', 'operation', 'domain']); w.writerows(out)
    os.remove(src)
    man = os.path.join(module_dir, '__manifest__.py')
    t = open(man).read().replace('security/ir.model.access.csv', 'security/ir.access.csv')
    open(man, 'w').write(t)
    return out

if __name__ == '__main__':
    for d in sys.argv[1:]:
        for row in convert(d):
            print(d, row)
