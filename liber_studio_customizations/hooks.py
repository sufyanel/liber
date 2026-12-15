"""Adopt the existing records when the module is installed on the Liber database.

The records were made in 17.0 from the front end (Odoo Studio, Settings > Technical) or by theme scripts. They are
bound to this module's external ids before its data is loaded, so the load updates them in place: same ids, no
copies, history and links kept. On a database without them (a new database) nothing is found and the module simply
creates its records."""
import logging

from odoo.tools.sql import column_exists

_logger = logging.getLogger(__name__)

MODULE = 'liber_studio_customizations'

# Studio views (17.0) -> this module's ids
STUDIO_VIEWS = {
    'odoo_studio_account__3a127e64-20d8-4a7e-840b-b97e36a35fd1': 'account_move_form',
    'odoo_studio_account__75a5f55d-d10c-49fb-9edc-59ea054953cc': 'account_out_invoice_list',
    'odoo_studio_account__c5c13c63-0458-4e8e-82b9-2f1fc3f62247': 'account_in_invoice_list',
    'odoo_studio_account__ddab76b6-8194-453c-b9d6-f8814067924c': 'account_move_list',
    'odoo_studio_account__b4b1e783-319d-4831-ae61-d412b48be0b8': 'account_move_line_list',
    'odoo_studio_analytic_933b6307-d87f-47ed-bfb5-61aec4bd41a6': 'analytic_account_form',
    'odoo_studio_account__9fd639c7-387b-4fae-9ab6-e9965acd5b8c': 'analytic_account_list',
    'odoo_studio_purchase_77f335e5-3c4b-4c63-a437-e15a2d7592e2': 'purchase_order_list',
    'odoo_studio_stock_pi_298436d9-b494-4039-91eb-314f87d172ee': 'stock_picking_form',
    'odoo_studio_stock_mo_02249612-6b3c-478f-bf4c-0b487ffc8e0a': 'stock_move_list',
    'odoo_studio_stock_mo_baef3810-4c91-4db5-aa3a-92585c245c2e': 'stock_move_line_list',
    'odoo_studio_sale_ord_f382318a-a55b-4995-91e4-8cd595b1e92f': 'sale_quotation_list',
    'odoo_studio_product__f77e45f4-4c8e-4ab3-be12-a46067f549c8': 'product_template_form',
    'odoo_studio_product__19a8bd59-92a9-476d-a259-872130836c2f': 'product_template_list',
    'odoo_studio_ir_model_ffda5258-78b6-47c9-a4ee-e88b248e3402': 'ir_model_fields_list',
}
# Views created by the 17.0 theme scripts (no external id), found by their key
KEYED_VIEWS = {
    'liber_variant_docs.x_variant_description_form': 'product_product_form_variant_description',
    'liber_variant_docs.hide_seo_4861': 'product_template_form_hide_seo',
    'liber_variant_docs.lines': 'variant_lines',
    'liber_variant_docs.delivery_done': 'variant_delivery_done',
    'liber_variant_docs.delivery_serial': 'variant_delivery_serial',
    'liber_variant_docs.delivery_moves': 'variant_delivery_moves',
    'liber_variant_docs.invoice': 'variant_invoice',
    'liber_variant_docs.sale_order': 'variant_sale_order',
}
# Automation rules (17.0, made in Settings > Technical > Automation Rules), found by name and model
AUTOMATIONS = {
    ('Setting Responsible Person to Katie Rittenhouse', 'stock.picking'): 'automation_responsible_katie',
    ('Setting Responsible Person to Nicole Amsrud', 'stock.picking'): 'automation_responsible_nicole',
    ('Setting Responsible Person to Jesus Rocha', 'stock.picking'): 'automation_responsible_jesus',
    ('Send Website Confirmed Orders to Group Inbox', 'sale.order'): 'automation_website_order',
}
SERVER_ACTIONS = {
    ('Route Application', 'product.product'): 'action_route_application',
    ('Delete Product Attributes', 'product.template'): 'action_delete_product_attributes',
}


def _bind(env, model, res_id, name, noupdate=False):
    cr = env.cr
    cr.execute("DELETE FROM ir_model_data WHERE module = %s AND name = %s", [MODULE, name])
    cr.execute("""INSERT INTO ir_model_data (module, name, model, res_id, noupdate, create_date, write_date)
                  VALUES (%s, %s, %s, %s, %s, now() at time zone 'UTC', now() at time zone 'UTC')""",
               [MODULE, name, model, res_id, noupdate])


def pre_init_hook(env):
    cr = env.cr
    adopted = 0
    # 1. Studio views: move them from studio_customization to this module
    for studio_name, name in STUDIO_VIEWS.items():
        cr.execute("SELECT res_id FROM ir_model_data WHERE module = 'studio_customization' AND name = %s AND model = 'ir.ui.view'",
                   [studio_name])
        row = cr.fetchone()
        if row:
            cr.execute("DELETE FROM ir_model_data WHERE module = 'studio_customization' AND name = %s", [studio_name])
            _bind(env, 'ir.ui.view', row[0], name)
            adopted += 1
    # 2. Views made by the theme scripts
    for key, name in KEYED_VIEWS.items():
        cr.execute("SELECT id FROM ir_ui_view WHERE key = %s ORDER BY id LIMIT 1", [key])
        row = cr.fetchone()
        if row:
            _bind(env, 'ir.ui.view', row[0], name)
            adopted += 1
    # The 17.0 copy of the variant description on the "easy edit" variant form is not used by Odoo 20
    cr.execute("DELETE FROM ir_ui_view WHERE key = 'liber_variant_docs.x_variant_description_easy'")
    # 3. Studio fields: this module defines them in Python now (same columns); Studio no longer owns them
    cr.execute("""DELETE FROM ir_model_data d USING ir_model_fields f
                   WHERE d.module = 'studio_customization' AND d.model = 'ir.model.fields' AND d.res_id = f.id
                     AND (f.model, f.name) IN (('account.move', 'x_studio_datetime_field_6n3_1j9ce2dr9'),
                                               ('account.move', 'x_studio_restocking_fee_'),
                                               ('account.move.line', 'x_studio_date_field_23r_1j3j8p59e'),
                                               ('account.move.line', 'x_studio_include_in_restocking_fee'),
                                               ('account.move.line', 'x_studio_include_in_restocking_fee_'),
                                               ('account.move.line', 'x_studio_include_in_restocking_fee_1'),
                                               ('product.template', 'x_seo_description'),
                                               ('purchase.order', 'x_studio_date_field_V7Ltz'),
                                               ('purchase.order', 'x_studio_date_field_k38hF'),
                                               ('purchase.order', 'x_studio_date_field_nV2L6'),
                                               ('purchase.order', 'x_studio_date_field_yr5U1'),
                                               ('stock.picking', 'x_customer_of'))""")
    # The check box below was marked required in Studio but old journal items are empty, so Odoo logged an error
    # at every update. It is not shown anywhere: empty means "not ticked".
    if column_exists(cr, 'account_move_line', 'x_studio_include_in_restocking_fee_1'):
        cr.execute("UPDATE account_move_line SET x_studio_include_in_restocking_fee_1 = false WHERE x_studio_include_in_restocking_fee_1 IS NULL")
    # 4. Automation rules and their actions, the e-mail template, the product actions
    for (name, model), xmlid in AUTOMATIONS.items():
        cr.execute("""SELECT a.id FROM base_automation a JOIN ir_model m ON m.id = a.model_id
                       WHERE a.name->>'en_US' = %s AND m.model = %s ORDER BY a.id LIMIT 1""", [name, model])
        row = cr.fetchone()
        if not row:
            continue
        _bind(env, 'base.automation', row[0], xmlid, noupdate=True)
        cr.execute("SELECT id, value FROM ir_act_server WHERE base_automation_id = %s ORDER BY id", [row[0]])
        actions = cr.fetchall()
        if xmlid == 'automation_responsible_jesus' and len(actions) > 1:
            # stray copy of Katie's action (sets user 29 before Jesus): removed
            stray = [a[0] for a in actions if a[1] == '29']
            if stray:
                cr.execute("DELETE FROM ir_act_server WHERE id IN %s", [tuple(stray)])
                actions = [a for a in actions if a[0] not in stray]
        if actions:
            _bind(env, 'ir.actions.server', actions[-1][0], xmlid + '_action', noupdate=True)
        adopted += 1
    cr.execute("""SELECT t.id FROM mail_template t JOIN ir_model m ON m.id = t.model_id
                   WHERE t.name->>'en_US' = 'New Website Order Confirmaton' AND m.model = 'sale.order' ORDER BY t.id LIMIT 1""")
    row = cr.fetchone()
    if row:
        _bind(env, 'mail.template', row[0], 'mail_template_website_order', noupdate=True)
    for (name, model), xmlid in SERVER_ACTIONS.items():
        cr.execute("""SELECT s.id FROM ir_act_server s JOIN ir_model m ON m.id = s.model_id
                       WHERE s.name->>'en_US' = %s AND m.model = %s AND s.base_automation_id IS NULL ORDER BY s.id LIMIT 1""",
                   [name, model])
        row = cr.fetchone()
        if row:
            _bind(env, 'ir.actions.server', row[0], xmlid, noupdate=True)
    # 5. The Studio "Restocking Fee" server action is replaced by the Python button on the credit note
    cr.execute("""DELETE FROM ir_act_server s USING ir_model m
                   WHERE m.id = s.model_id AND m.model = 'account.move' AND s.name->>'en_US' = 'Restocking Fee'
                     AND s.state = 'code' AND NOT EXISTS (SELECT 1 FROM ir_model_data d WHERE d.model = 'ir.actions.server' AND d.res_id = s.id)""")
    # 6. "PO Chatter - Company Sender": an automation without any action that ran on every chatter message.
    #    Its action was lost before the upgrade; archived so it no longer runs for nothing.
    cr.execute("""UPDATE base_automation a SET active = false FROM ir_model m
                   WHERE m.id = a.model_id AND m.model = 'mail.message' AND a.name->>'en_US' ILIKE 'PO Chatter%%'
                     AND NOT EXISTS (SELECT 1 FROM ir_act_server s WHERE s.base_automation_id = a.id)""")
    _logger.info("Liber Studio customizations: %s existing records adopted", adopted)
