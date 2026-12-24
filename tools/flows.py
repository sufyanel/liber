# End-to-end process flows on a real-data copy. Runs inside `odoo shell`.
# Every flow runs in a savepoint and the whole transaction is rolled back.
import json, traceback, datetime, time
from odoo import fields, Command

RES = []
admin = env.ref('base.user_admin')
companies = env['res.company'].search([])
ctx = dict(tracking_disable=False, mail_notify_force_send=False, allowed_company_ids=companies.ids)
E = env(user=admin, context=ctx)


def run(name, company, fn):
    t = time.time()
    r = {'flow': name, 'company': company.name if company else '-', 'ok': False}
    try:
        with E.cr.savepoint():
            out = fn(E(context=dict(ctx, allowed_company_ids=[company.id] + [c for c in companies.ids if c != company.id])) if company else E)
            r['ok'] = True
            r['detail'] = out
    except Exception as e:
        r['error'] = f'{type(e).__name__}: {e}'[:500]
        tb = traceback.format_exc().splitlines()
        r['where'] = [l.strip() for l in tb if 'File "' in l][-4:]
        r['tb'] = '\n'.join(tb[-25:])
    r['sec'] = round(time.time() - t, 1)
    RES.append(r)
    open('/tmp/flows.jsonl','a').write(json.dumps(r, default=str)+'\n')
    print(('OK  ' if r['ok'] else 'FAIL'), name, '|', r['company'], '|', r.get('detail') or r.get('error'), flush=True)


def pick(env, model, domain, order='id desc'):
    rec = env[model].search(domain, limit=1, order=order)
    if not rec:
        raise Exception(f'no sample {model} {domain}')
    return rec


def product_for(env, company, purchase=False):
    dom = [('company_id', 'in', [False, company.id]), ('active', '=', True), ('type', '=', 'consu'),
           ('sale_ok' if not purchase else 'purchase_ok', '=', True)]
    # prefer products actually sold/bought by this company
    line_model = 'purchase.order.line' if purchase else 'sale.order.line'
    lines = env[line_model].search([('company_id', '=', company.id), ('product_id.type', '=', 'consu'),
                                    ('product_id.active', '=', True)], limit=1, order='id desc')
    if lines:
        return lines.product_id
    return pick(env, 'product.product', dom)


def partner_for(env, company, kind):
    model = 'sale.order' if kind == 'customer' else 'purchase.order'
    o = env[model].search([('company_id', '=', company.id), ('state', 'in', ['sale', 'purchase', 'done'])], limit=1, order='id desc')
    return o.partner_id if o else pick(env, 'res.partner', [('company_id', 'in', [False, company.id]), ('is_company', '=', True)])


def validate_picking(picks):
    for p in picks.filtered(lambda p: p.state not in ('done', 'cancel')):
        p.action_assign()
        for m in p.move_ids:
            m.quantity = m.product_uom_qty
            m.picked = True
        res = p.button_validate()
        if isinstance(res, dict) and res.get('res_model'):
            w = p.env[res['res_model']].with_context(res.get('context', {}))
            wiz = w.create({}) if res['res_model'] != 'stock.backorder.confirmation' else w.create({'pick_ids': [Command.set(p.ids)]})
            for meth in ('process', 'action_confirm', 'process_cancel_backorder'):
                if hasattr(wiz, meth):
                    getattr(wiz, meth)()
                    break
    return picks.mapped('state')


def pay(env, moves):
    w = env['account.payment.register'].with_context(active_model='account.move', active_ids=moves.ids).create({})
    w.action_create_payments()
    return moves.mapped('payment_state')


def render(env, report_ref, recs):
    rep = env.ref(report_ref) if isinstance(report_ref, str) else report_ref
    html, _ = env['ir.actions.report']._render_qweb_html(rep.report_name, recs.ids)
    return len(html)


# ---------------- flows ----------------
def sale_flow(company):
    def f(env):
        cust = partner_for(env, company, 'customer')
        prod = product_for(env, company)
        so = env['sale.order'].with_company(company).create({
            'partner_id': cust.id, 'company_id': company.id,
            'order_line': [Command.create({'product_id': prod.id, 'product_uom_qty': 2, 'price_unit': 100})]})
        so.action_confirm()
        drop = so.order_line.sudo().purchase_line_ids.order_id
        st = []
        if drop:
            drop.button_confirm()
            st = ['linked PO ' + drop[0].name] + validate_picking(drop.picking_ids)
        st += validate_picking(so.picking_ids)
        inv = so._create_invoices()
        inv.action_post()
        ps = pay(env, inv)
        n1 = render(env, 'sale.action_report_saleorder', so)
        try:
            with env.cr.savepoint():
                n2 = render(env, 'account.account_invoices', inv)
        except Exception as e:
            n2 = 'local-only:' + ('show_signature_area' if 'show_signature_area' in str(e) else str(e)[:60])
        n3 = render(env, 'stock.action_report_delivery', (so.picking_ids or drop.picking_ids)[:1]) if (so.picking_ids or drop) else 0
        return f'{so.name} {prod.default_code or prod.display_name[:25]} pick={st} {inv.name} {ps} pdf={n1},{n2},{n3}'
    return f


def purchase_flow(company):
    def f(env):
        vend = partner_for(env, company, 'vendor')
        prod = product_for(env, company, purchase=True)
        po = env['purchase.order'].with_company(company).create({
            'partner_id': vend.id, 'company_id': company.id,
            'order_line': [Command.create({'product_id': prod.id, 'product_qty': 3, 'price_unit': 40})]})
        po.button_confirm()
        st = validate_picking(po.picking_ids)
        act = po.action_create_invoice()
        bill = env['account.move'].browse(act.get('res_id')) if act.get('res_id') else po.invoice_ids
        bill.invoice_date = fields.Date.today()
        bill.action_post()
        ps = pay(env, bill)
        n = render(env, 'purchase.action_report_purchase_order', po)
        return f'{po.name} pick={st} {bill.name} {ps} pdf={n}'
    return f


def multi_confirm_flow(company):
    def f(env):
        cust = partner_for(env, company, 'customer')
        prod = product_for(env, company)
        sos = env['sale.order'].with_company(company).create([{
            'partner_id': cust.id, 'company_id': company.id,
            'order_line': [Command.create({'product_id': prod.id, 'product_uom_qty': 1})]} for _ in range(2)])
        sos.action_multi_confirm()
        vend = partner_for(env, company, 'vendor')
        pos = env['purchase.order'].with_company(company).create([{
            'partner_id': vend.id, 'company_id': company.id,
            'order_line': [Command.create({'product_id': prod.id, 'product_qty': 1, 'price_unit': 1})]} for _ in range(2)])
        pos.action_multi_confirm()
        return f'SO {sos.mapped("state")} PO {pos.mapped("state")}'
    return f


def crm_flow(company):
    def f(env):
        cust = partner_for(env, company, 'customer')
        lead = env['crm.lead'].with_company(company).create({'name': 'Flow test lead', 'partner_id': cust.id, 'type': 'opportunity', 'company_id': company.id})
        act = lead.action_sale_quotations_new()
        so = env['sale.order'].with_context(act.get('context', {})).create({'partner_id': cust.id, 'opportunity_id': lead.id, 'company_id': company.id})
        lead.action_set_won_rainbowman()
        return f'{lead.stage_id.name} {so.name}'
    return f


def inventory_flow(company):
    def f(env):
        wh = pick(env, 'stock.warehouse', [('company_id', '=', company.id)])
        prod = product_for(env, company)
        if not prod.is_storable:
            prod.product_tmpl_id.is_storable = True
        q = env['stock.quant'].with_context(inventory_mode=True).create({'product_id': prod.id, 'location_id': wh.lot_stock_id.id, 'inventory_quantity': 7})
        q.action_apply_inventory()
        int_type = wh.int_type_id
        dest = env['stock.location'].create({'name': 'Flow bin', 'location_id': wh.lot_stock_id.id, 'company_id': company.id})
        p = env['stock.picking'].create({'picking_type_id': int_type.id, 'location_id': wh.lot_stock_id.id, 'location_dest_id': dest.id,
                                         'company_id': company.id,
                                         'move_ids': [Command.create({'product_id': prod.id, 'product_uom_qty': 2, 'location_id': wh.lot_stock_id.id, 'location_dest_id': dest.id})]})
        p.action_confirm()
        st = validate_picking(p)
        return f'{wh.code} adj=7 internal={st}'
    return f


def refund_flow(company):
    def f(env):
        inv = pick(env, 'account.move', [('company_id', '=', company.id), ('move_type', '=', 'out_invoice'), ('state', '=', 'posted')])
        w = env['account.move.reversal'].with_context(active_model='account.move', active_ids=inv.ids).create({'journal_id': inv.journal_id.id, 'reason': 'flow'})
        res = w.refund_moves()
        cn = env['account.move'].browse(res.get('res_id')) if res.get('res_id') else env['account.move']
        cn.action_post()
        return f'{inv.name} -> {cn.name} {cn.state}'
    return f


def restock_fee_flow(company):
    def f(env):
        cn = env['account.move'].search([('company_id', '=', company.id), ('move_type', '=', 'out_refund'), ('state', '=', 'draft')], limit=1)
        if not cn:
            inv = pick(env, 'account.move', [('company_id', '=', company.id), ('move_type', '=', 'out_invoice'), ('state', '=', 'posted')])
            w = env['account.move.reversal'].with_context(active_model='account.move', active_ids=inv.ids).create({'journal_id': inv.journal_id.id, 'reason': 'flow'})
            cn = env['account.move'].browse(w.refund_moves().get('res_id'))
        if not cn.invoice_line_ids.filtered(lambda l: l.display_type == 'product'):
            return 'credit note has no product lines (skipped)'
        cn.x_studio_restocking_fee_ = 15
        cn.invoice_line_ids.filtered(lambda l: l.display_type == 'product').write({'x_studio_include_in_restocking_fee_': True})
        before = cn.amount_total
        cn.action_liber_restocking_fee()
        fee = cn.invoice_line_ids.filtered(lambda l: 'restocking' in (l.name or '').lower())
        cn.action_post()
        return f'{cn.name} total {before:.2f} -> {cn.amount_total:.2f} fee line {fee.price_subtotal:.2f} {cn.state}'
    return f


def mrp_flow(company):
    def f(env):
        bom = pick(env, 'mrp.bom', [('company_id', 'in', [False, company.id]), ('type', '=', 'normal')])
        prod = bom.product_id or bom.product_tmpl_id.product_variant_id
        mo = env['mrp.production'].create({'product_id': prod.id, 'bom_id': bom.id, 'product_qty': 1, 'company_id': company.id})
        mo.action_confirm()
        mo.qty_producing = 1
        for m in mo.move_raw_ids:
            m.quantity = m.product_uom_qty
            m.picked = True
        res = mo.button_mark_done()
        if isinstance(res, dict) and res.get('res_model'):
            w = env[res['res_model']].with_context(res.get('context', {})).create({})
            for meth in ('action_confirm', 'process', 'action_backorder'):
                if hasattr(w, meth):
                    getattr(w, meth)()
                    break
        return f'{mo.name} {mo.state}'
    return f


def expense_flow(company):
    def f(env):
        emp = pick(env, 'hr.employee', [('company_id', '=', company.id)])
        prod = env['product.product'].search([('can_be_expensed', '=', True), ('company_id', 'in', [False, company.id])], limit=1)
        exp = env['hr.expense'].create({'name': 'Flow expense', 'employee_id': emp.id, 'product_id': prod.id, 'total_amount_currency': 25, 'company_id': company.id})
        if hasattr(exp, 'action_submit_expenses'):
            exp.action_submit_expenses()
        sheet = exp.sheet_id if 'sheet_id' in exp._fields else None
        if sheet:
            sheet.action_approve_expense_sheets()
            sheet.action_sheet_move_post()
            st = sheet.state
        else:
            for m in ('action_submit', 'action_approve', 'action_post'):
                if hasattr(exp, m):
                    getattr(exp, m)()
            st = exp.state
        n = render(env, 'hr_expense.action_report_hr_expense_sheet', sheet) if sheet else render(env, env['ir.actions.report'].search([('model', '=', 'hr.expense')], limit=1), exp)
        return f'{emp.name} {st} pdf={n}'
    return f


def project_flow(company):
    def f(env):
        pr = env['project.project'].create({'name': 'Flow project', 'company_id': company.id})
        t = env['project.task'].create({'name': 'Flow task', 'project_id': pr.id})
        emp = env['hr.employee'].search([('company_id', '=', company.id), ('user_id', '!=', False)], limit=1)
        if emp:
            env['account.analytic.line'].create({'name': 'work', 'task_id': t.id, 'project_id': pr.id, 'unit_amount': 1.5, 'employee_id': emp.id})
        return f'{pr.name} hours={t.effective_hours}'
    return f


for c in companies:
    run('sale to cash', c, sale_flow(c))
    run('procure to pay', c, purchase_flow(c))
    run('multi confirm (custom)', c, multi_confirm_flow(c))
    run('crm to quotation', c, crm_flow(c))
    run('inventory adjust + transfer', c, inventory_flow(c))
    run('credit note', c, refund_flow(c))
    run('restocking fee (custom)', c, restock_fee_flow(c))
    run('manufacturing', c, mrp_flow(c))
    run('expense', c, expense_flow(c))
    run('project + timesheet', c, project_flow(c))

# ---------------- custom crons ----------------
MODS = [l.strip() for l in open('/tmp/mods.txt')]
crons = env['ir.cron'].browse(env['ir.model.data'].search([('module', 'in', MODS), ('model', '=', 'ir.cron')]).mapped('res_id')).exists()
for cr_ in crons:
    def f(env, cr_=cr_):
        c = env['ir.cron'].browse(cr_.id)
        c.ir_actions_server_id.with_context(lastcall=False).run()
        return f'{c.ir_actions_server_id.model_id.model} active={c.active}'
    run(f'cron: {cr_.name}', None, f)

# ---------------- custom reports ----------------
reps = env['ir.actions.report'].browse(env['ir.model.data'].search([('module', 'in', MODS), ('model', '=', 'ir.actions.report')]).mapped('res_id')).exists()
reps |= env['ir.actions.report'].search([('report_name', 'in', ['stock.report_deliveryslip', 'hr_expense.report_expense_sheet', 'account.report_invoice_with_payments'])])
for rep in reps:
    def f(env, rep=rep):
        recs = env[rep.model].search([], limit=3, order='id desc')
        return f'{rep.model} n={len(recs)} html={render(env, rep, recs)}'
    run(f'report: {rep.name}', None, f)

# ---------------- custom mail templates ----------------
tpls = env['mail.template'].browse(env['ir.model.data'].search([('module', 'in', MODS), ('model', '=', 'mail.template')]).mapped('res_id')).exists()
for t in tpls:
    def f(env, t=t):
        rec = env[t.model].search([], limit=1, order='id desc')
        if not rec:
            return 'no record to render'
        vals = t._generate_template(rec.ids, ['subject', 'body_html', 'email_to', 'partner_to'])[rec.id]
        return f'{t.model} subject={str(vals.get("subject"))[:40]!r} body={len(vals.get("body_html") or "")}'
    run(f'mail template: {t.name}', None, f)

# ---------------- custom server actions (record-bound, safe types) ----------------
acts = env['ir.actions.server'].browse(env['ir.model.data'].search([('module', 'in', MODS), ('model', '=', 'ir.actions.server')]).mapped('res_id')).exists()
for a in acts.filtered(lambda a: a.state == 'code' and not a.ir_cron_ids).sorted(lambda a: 'menu' in (a.name or '').lower()):
    def f(env, a=a):
        if not a.exists():
            return 'removed by an earlier rebuild action (recreated by its module)'
        rec = env[a.model_id.model].search([], limit=1, order='id desc')
        res = a.with_context(active_model=a.model_id.model, active_id=rec.id, active_ids=rec.ids).run()
        return f'{a.model_id.model} -> {type(res).__name__}'
    run(f'server action: {a.name}', None, f)

json.dump(RES, open('/tmp/flows.json', 'w'), indent=1, default=str)
print('TOTAL', len(RES), 'FAILED', sum(1 for r in RES if not r['ok']))
env.cr.rollback()
