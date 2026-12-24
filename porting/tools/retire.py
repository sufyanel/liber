# Go-live step 2: uninstall the retired modules (account_parent replaced by liber_account_hierarchy;
# tc_bordignon_images one-time data; bulk_sales_order_confirmation (now in multiple_order_confirm); liber_website_fix empty; liber_odoo20_action_fix superseded).
NAMES = ['tc_bordignon_images', 'liber_website_fix', 'liber_odoo20_action_fix', 'account_parent',
         'bulk_sales_order_confirmation']
Mod = env['ir.module.module']
print('BEFORE', [(m.name, m.state) for m in Mod.search([('name', 'in', NAMES)])])
for name in NAMES:
    m = Mod.search([('name', '=', name)])
    if m and m.state in ('installed', 'to upgrade'):
        m.button_immediate_uninstall()
# Leftover records of imported modules that were uninstalled in 17.0 (liber_email_templates,
# liber_portal_own_documents): an imported module has no code to reinstall from, so its Apps entry goes.
left = Mod.search([('imported', '=', True), ('state', '=', 'uninstalled')])
print('REMOVE uninstalled imported', left.mapped('name'))
left.unlink()
env.cr.commit()
print('AFTER', [(m.name, m.state) for m in Mod.search([('name', 'in', NAMES)])], '(imported modules are removed entirely)')
