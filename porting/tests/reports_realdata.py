import re
env = env(context=dict(env.context, allowed_company_ids=[8, 6, 1, 2, 3, 7]))
checks = [('sale.action_report_saleorder', 'sale.order', [('state', '=', 'sale'), ('company_id', '=', 8)]),
          ('account.account_invoices', 'account.move', [('move_type', '=', 'out_invoice'), ('state', '=', 'posted'), ('company_id', '=', 8)]),
          ('stock.action_report_delivery', 'stock.picking', [('picking_type_code', '=', 'outgoing'), ('state', '=', 'done'), ('company_id', '=', 8)]),
          ('stock.action_report_delivery', 'stock.picking', [('picking_type_code', '=', 'outgoing'), ('state', '=', 'assigned')])]
for xid, model, dom in checks:
    rec = env[model].search(dom, limit=1, order='id desc')
    r = env.ref(xid)
    html = r._render_qweb_html(r.report_name, rec.ids)[0].decode()
    pdf = r._render_qweb_pdf(r.report_name, rec.ids)[0]
    heads = [re.sub(r'<[^>]+>|\s+', ' ', h).strip() for h in re.findall(r'<th[^>]*>(.*?)</th>', html, re.S)]
    print('%-32s %-14s pdf=%6d bytes pdf_ok=%s columns=%s' % (xid, rec.name, len(pdf), pdf[:4] == b'%PDF', [h for h in heads if h]))
# product labels incl. Liber's demo layout
tmpl = env['product.template'].search([('company_id', 'in', [8, False]), ('sale_ok', '=', True)], limit=2)
for fmt in ['2x7', 'demo_label']:
    w = env['product.label.layout'].create({'product_tmpl_ids': [(6, 0, tmpl.ids)], 'print_format': fmt})
    act = w.process()
    rep = env['ir.actions.report']._get_report_from_name(act['report_name'])
    pdf = rep._render_qweb_pdf(act['report_name'], act.get('data', {}).get('active_ids') or tmpl.ids, data=act.get('data'))[0]
    print('label %-11s report=%s pdf_ok=%s %d bytes' % (fmt, act['report_name'], pdf[:4] == b'%PDF', len(pdf)))
env.cr.rollback()
