from odoo.addons.liber_account_hierarchy.hierarchy import build_account_hierarchy, header_key
assert header_key('01.1.100') == '01.1.1' and header_key('01.1') == '01.1.' and header_key('02.1.1001') == '02.1.1001.'
co = env.company
A = env['account.account']
def acc(code, t='asset_current'):
    return A.create({'code': code, 'name': 'T ' + code, 'account_type': t, 'company_ids': [(6, 0, co.ids)]})
h = {c: acc(c, 'off_balance') for c in ['91', '91.1', '91.1.100', '91.1.200', '91.1.1001']}
p = {c: acc(c) for c in ['91.1.101', '91.1.199', '91.1.201', '91.1.1001.5', '91.01.102', '91.0.001']}
manual = acc('91.1.150'); manual.parent_id = h['91']
s = build_account_hierarchy(env)
exp = {'91.1': '91', '91.1.100': '91.1', '91.1.200': '91.1', '91.1.1001': '91.1.100', '91.1.101': '91.1.100',
       '91.1.199': '91.1.100', '91.1.201': '91.1.200', '91.1.1001.5': '91.1.1001', '91.01.102': '91', '91.0.001': '91'}
allx = {**h, **p}
for code, parent in exp.items():
    got = allx[code].parent_id.code
    assert got == parent, (code, got, parent)
assert manual.parent_id == h['91'], 'manual link must be kept'
assert not h['91'].parent_id
s2 = build_account_hierarchy(env)
assert sum(x['linked'] for x in s2) == 0, s2
env.ref('liber_account_hierarchy.action_rebuild_account_hierarchy').run()
# --- 2nd pass: posting account on a section code, numeric codes placed by type, missing section header
sec = acc('92', 'expense')                       # posting account on a section code
e1 = acc('92.1.101', 'expense'); e2 = acc('92.2.101', 'expense')
h921 = acc('92.1', 'off_balance'); h922 = acc('92.2', 'off_balance')
num = acc('699123', 'expense')                   # Odoo-style numeric code
c1 = acc('91.1.150x', 'asset_cash')              # not a header pattern, stays where the rule puts it
cash_num = acc('109987', 'asset_cash')
build_account_hierarchy(env)
assert h921.parent_id == sec and h922.parent_id == sec, (h921.parent_id.code, h922.parent_id.code)
assert e1.parent_id == h921 and e2.parent_id == h922
assert num.parent_id == sec, num.parent_id.code    # deepest header shared by all dotted expense accounts
print('cash numeric ->', cash_num.parent_id.code)
print('PASS account_hierarchy', [(x['company'], x['linked'], x['kept']) for x in s])
