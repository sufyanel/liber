# Rebuild an imported (Apps > Import Module) module as source files from its database records.
# Run in `odoo-bin shell` on a COPY of the database:  EXPORT_MODULE=... EXPORT_DIR=... sh20.sh DB export_imported.py
# Keeps every record's xml id and noupdate flag, so updating the module from the files adopts the existing records.
import os, re, base64
from lxml import etree

MODULE = os.environ['EXPORT_MODULE']
OUT = os.environ['EXPORT_DIR']
SKIP_NAMES = re.compile(os.environ.get('EXPORT_SKIP', r'^$'))    # generated at runtime: stay in the database only
env = env(context=dict(env.context, lang='en_US', active_test=False))
IMD = env['ir.model.data']
MAGIC = {'id', 'create_uid', 'create_date', 'write_uid', 'write_date', 'display_name', '__last_update'}
SKIP = {
    'ir.model': {'field_id', 'inherited_model_ids', 'access_ids', 'rule_ids', 'view_ids', 'count', 'modules'},
    'ir.model.fields': {'selection_ids', 'modules', 'model_fields_id'},
    'ir.ui.view': {'arch_db', 'arch_fs', 'arch_prev', 'arch_updated', 'inherit_children_ids', 'model_data_id', 'xml_id',
                   'arch_base', 'arch', 'model_ids', 'first_page_id', 'page_ids', 'theme_template_id', 'controller_page_ids'},
    'ir.actions.act_window': {'view_ids', 'views', 'xml_id', 'binding_view_types'},
    'ir.actions.server': {'xml_id', 'child_ids', 'webhook_sample_payload', 'available_model_ids', 'value_field_to_show',
                          'update_field_type', 'update_related_model_id', 'update_m2m_operation', 'update_boolean_value',
                          'evaluation_type', 'selection_value', 'resource_ref', 'html_value', 'webhook_field_ids'},
    'ir.cron': {'xml_id', 'child_ids', 'lastcall', 'nextcall', 'failure_count', 'first_failure_date', 'progress_ids'},
    'ir.actions.report': {'xml_id', 'attachment_use'},
    'res.groups': {'user_ids', 'all_user_ids', 'users', 'all_implied_ids', 'implied_by_ids', 'all_implied_by_ids', 'view_access',
                   'menu_access', 'model_access', 'rule_groups', 'access_ids', 'full_name', 'api_key_duration'},
    'base.automation': {'last_run', 'webhook_uuid', 'url', 'log_webhook_calls', 'least_delay_msg', 'trg_selection_field_id'},
    'ir.module.category': {'child_ids', 'module_ids', 'group_ids', 'privilege_ids'},
}
counts = {}

def xid_of(rec):
    if not rec:
        return None
    x = IMD.search([('model', '=', rec._name), ('res_id', '=', rec.id)], order='id', limit=1)
    if not x:
        return None
    return x.name if x.module == MODULE else '%s.%s' % (x.module, x.name)

def text_value(f, v):
    if f.type in ('date', 'datetime'):
        return str(v)
    return v if isinstance(v, str) else str(v)

def add_field(node, rec, fname):
    f = rec._fields[fname]
    v = rec[fname]
    if f.type == 'boolean':
        etree.SubElement(node, 'field', name=fname, eval=str(bool(v)))
    elif v in (False, None, '') and f.type not in ('integer', 'float', 'monetary'):
        return
    elif f.type in ('integer', 'float', 'monetary'):
        if v:
            etree.SubElement(node, 'field', name=fname, eval=repr(v))
    elif f.type == 'many2one':
        x = xid_of(v)
        if x:
            etree.SubElement(node, 'field', name=fname, ref=x)
        else:
            print('WARN no xmlid', rec._name, rec.id, fname, v)
    elif f.type == 'many2many':
        refs = [xid_of(r) for r in v]
        if None in refs:
            print('WARN m2m without xmlid', rec._name, rec.id, fname, [r.id for r, x in zip(v, refs) if not x])
        refs = [r for r in refs if r]
        etree.SubElement(node, 'field', name=fname, eval='[(6, 0, [%s])]' % ', '.join("ref('%s')" % r for r in refs))
    elif f.type == 'reference':
        x = xid_of(v)
        if x:
            etree.SubElement(node, 'field', name=fname, ref=x)
    elif f.type == 'binary':
        e = etree.SubElement(node, 'field', name=fname, type='base64')
        e.text = (base64.b64encode(v) if isinstance(v, bytes) else v).decode() if not isinstance(v, str) else v
    elif f.type == 'one2many':
        return
    else:
        e = etree.SubElement(node, 'field', name=fname)
        e.text = text_value(f, v)

def fields_for(rec):
    skip = MAGIC | SKIP.get(rec._name, set())
    out = []
    for name, f in rec._fields.items():
        if name in skip or not f.store or f.type == 'one2many':
            continue
        if f.compute and f.readonly and not f.inverse and rec._name != 'ir.model.fields':
            continue
        if f.related and rec._name != 'ir.model.fields':
            continue
        if name.startswith(('message_', 'activity_', 'website_message')) or name in ('rating_ids', 'has_message'):
            continue
        out.append(name)
    return out

def record_node(parent, x, rec):
    node = etree.SubElement(parent, 'record', id=x.name, model=rec._name)
    if rec._name == 'ir.ui.view':
        for fname in fields_for(rec):
            add_field(node, rec, fname)
        arch = etree.SubElement(node, 'field', name='arch', type='xml')
        arch.append(etree.fromstring(rec.arch_db.encode()))
    else:
        for fname in fields_for(rec):
            add_field(node, rec, fname)
    counts[rec._name] = counts.get(rec._name, 0) + 1

def write_file(path, records):
    root = etree.Element('odoo')
    for noupdate in (False, True):
        chunk = [(x, r) for x, r in records if bool(x.noupdate) == noupdate]
        if not chunk:
            continue
        data = etree.SubElement(root, 'data', noupdate='1') if noupdate else etree.SubElement(root, 'data')
        for x, r in chunk:
            record_node(data, x, r)
    if len(root):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        etree.indent(root, space='    ')
        with open(path, 'wb') as fh:
            fh.write(etree.tostring(root, encoding='utf-8', xml_declaration=True, pretty_print=True))
        return os.path.relpath(path, OUT)

xids = IMD.search([('module', '=', MODULE)], order='id')
by_model = {}
cron_parents = set()
for x in xids:
    if SKIP_NAMES.search(x.name):
        continue
    rec = env[x.model].browse(x.res_id).exists() if x.model in env else None
    if not rec:
        print('WARN missing record', x.model, x.name); continue
    by_model.setdefault(x.model, []).append((x, rec))
for x, c in by_model.get('ir.cron', []):
    cron_parents.add(c.ir_actions_server_id.id)
by_model['ir.actions.server'] = [(x, r) for x, r in by_model.get('ir.actions.server', []) if r.id not in cron_parents]

# ir.model.fields: one file per model, relations first is not needed (models are created first)
data_files = []
order = [('res.groups', 'security/groups.xml'), ('ir.module.category', None), ('ir.model', 'data/models.xml'),
         ('ir.model.fields', 'data/fields.xml'), ('ir.model.fields.selection', 'data/fields.xml'),
         ('report.paperformat', 'report/report.xml'), ('ir.ui.view', 'views/views.xml'),
         ('ir.actions.act_window', 'views/actions.xml'), ('ir.actions.act_window.view', 'views/actions.xml'),
         ('ir.actions.report', 'report/report.xml'), ('ir.actions.server', 'data/server_actions.xml'),
         ('base.automation', 'data/automations.xml'), ('ir.cron', 'data/crons.xml')]
xmodels = sorted(m for m in by_model if m.startswith('x_'))
handled = {m for m, _ in order} | set(xmodels) | {'ir.attachment', 'ir.asset', 'ir.ui.menu'}
for m in by_model:
    if m not in handled:
        print('WARN unhandled model', m, len(by_model[m]))

files = {}
for m, path in order:
    path = path or 'security/groups.xml'
    files.setdefault(path, []).extend(by_model.get(m, []))
# category must precede groups
cat = by_model.get('ir.module.category', [])
files['security/groups.xml'] = cat + [p for p in files.get('security/groups.xml', []) if p not in cat]
# fields: models' own fields before selection values; related/compute fields after plain ones
fl = files.get('data/fields.xml', [])
fl.sort(key=lambda p: (p[1]._name != 'ir.model.fields', bool(p[1]._name == 'ir.model.fields' and (p[1].related or p[1].compute))))
for path in ['security/groups.xml', 'data/models.xml', 'data/fields.xml', 'report/report.xml', 'views/views.xml',
             'views/actions.xml', 'data/server_actions.xml', 'data/automations.xml', 'data/crons.xml']:
    if path in files:
        recs = files[path]
        if path == 'views/views.xml':   # parents before inheriting views
            done, ordered = set(), []
            pending = list(recs)
            while pending:
                rest = []
                for p in pending:
                    if not p[1].inherit_id or p[1].inherit_id.id in done or p[1].inherit_id.id not in {q[1].id for q in recs}:
                        ordered.append(p); done.add(p[1].id)
                    else:
                        rest.append(p)
                if len(rest) == len(pending):
                    ordered += rest; break
                pending = rest
            recs = ordered
        r = write_file(os.path.join(OUT, path), recs)
        if r and r not in data_files:
            data_files.append(r)

# menus: <menuitem> in parent order
menus = sorted(by_model.get('ir.ui.menu', []), key=lambda p: (p[1].parent_path or ''))
if menus:
    root = etree.Element('odoo')
    for noupdate in (False, True):
        chunk = [(x, r) for x, r in menus if bool(x.noupdate) == noupdate]
        if not chunk:
            continue
        data = etree.SubElement(root, 'data', noupdate='1') if noupdate else etree.SubElement(root, 'data')
        for x, m in chunk:
            attrs = {'id': x.name, 'name': m.name, 'sequence': str(m.sequence)}
            if m.parent_id:
                attrs['parent'] = xid_of(m.parent_id) or ''
            if m.action:
                attrs['action'] = xid_of(m.action) or ''
            if m.group_ids:
                attrs['groups'] = ','.join(filter(None, (xid_of(g) for g in m.group_ids)))
            if m.web_icon:
                attrs['web_icon'] = m.web_icon
            etree.SubElement(data, 'menuitem', **{k: v for k, v in attrs.items() if v})
            counts['ir.ui.menu'] = counts.get('ir.ui.menu', 0) + 1
    etree.indent(root, space='    ')
    os.makedirs(os.path.join(OUT, 'views'), exist_ok=True)
    with open(os.path.join(OUT, 'views/menus.xml'), 'wb') as fh:
        fh.write(etree.tostring(root, encoding='utf-8', xml_declaration=True, pretty_print=True))
    data_files.append('views/menus.xml')

# x_ data records last (they may point at menus and actions)
for m in xmodels:
    r = write_file(os.path.join(OUT, 'data', m + '_data.xml'), by_model[m])
    if r:
        data_files.append(r)

# static files: attachments of the imported module, by their URL
assets = []
for x, att in by_model.get('ir.attachment', []):
    url = att.url or ''
    prefix = '/%s/' % MODULE
    if not url.startswith(prefix):
        print('WARN attachment without module url', att.name, url); continue
    rel = url[len(prefix):]
    p = os.path.join(OUT, rel)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, 'wb') as fh:
        fh.write(bytes(att.raw))
    counts['static file'] = counts.get('static file', 0) + 1
for x, a in by_model.get('ir.asset', []):
    assets.append((a.bundle, a.path.lstrip('/'), a.directive, a.sequence))

mod = env['ir.module.module'].search([('name', '=', MODULE)])
deps = mod.dependencies_id.mapped('name')
print('EXPORT data', data_files)
print('EXPORT assets', assets)
print('EXPORT deps', deps, '| meta', mod.shortdesc, '|', mod.summary, '|', mod.author, '|', mod.website, '|', mod.license, '|', mod.category_id.name)
print('EXPORT counts', counts)
env.cr.rollback()
