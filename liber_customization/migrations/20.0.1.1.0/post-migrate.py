"""Odoo's 17 -> 20 database upgrade converted QWeb views with its code tool but left the tool's internal marker
attribute __need_dedent__ in 20 stored views (website pages, website copies of the header and contact page, report
copies). Odoo 20 ignores the attribute but logs "Unknown directives or unused attributes" every time those views are
compiled, which fills the server log on every page view. The marker is removed in every language."""
import logging

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    cr.execute(r"""
        UPDATE ir_ui_view v
           SET arch_db = (SELECT jsonb_object_agg(t.key, regexp_replace(t.value, '\s__need_dedent__="-?[0-9]+"', '', 'g'))
                            FROM jsonb_each_text(v.arch_db) AS t)
         WHERE v.arch_db::text LIKE '%%__need_dedent__%%'
    """)
    if cr.rowcount:
        _logger.info("Liber 20.0 go-live: removed the upgrade tool's __need_dedent__ markers from %s views", cr.rowcount)
    # Quotation e-mail templates made in 17.0 ("Your quote will expire soon" and its copies): the company e-mail link
    # was written as t-attf-href="'mailto:%s' % {{ company.email }}", which prints that text literally into the link.
    bad = 't-attf-href="' + "'mailto:%s' % {{ company.email }}" + '"'
    good = 't-attf-href="mailto:{{ company.email }}"'
    cr.execute("""
        UPDATE mail_template t
           SET body_html = (SELECT jsonb_object_agg(x.key, replace(x.value, %s, %s)) FROM jsonb_each_text(t.body_html) AS x)
         WHERE strpos(t.body_html::text, %s) > 0
           AND NOT EXISTS (SELECT 1 FROM ir_model_data d WHERE d.model = 'mail.template' AND d.res_id = t.id)
    """, [bad, good, "'mailto:%s' % {{ company.email }}"])
    if cr.rowcount:
        _logger.info("Liber 20.0 go-live: fixed the company e-mail link in %s quotation e-mail templates", cr.rowcount)
    # A company whose default SALES tax is a purchase tax (RBC Industrial LLC: "Tax RBC (8.25%)", the purchase one)
    # makes every new product fail in Odoo 20 ("Cannot link inaccessible records in product.template.taxes_id"):
    # Odoo 20 checks the default against the field's domain (sales taxes only). Point it to the company's sales tax
    # with the same name and rate; the same check is done for the default purchase tax.
    for field, wanted in (('account_sale_tax_id', 'sale'), ('account_purchase_tax_id', 'purchase')):
        cr.execute(f"""
            SELECT c.id, c.name, t.id, t.name->>'en_US', t.amount
              FROM res_company c JOIN account_tax t ON t.id = c.{field}
             WHERE t.type_tax_use != %s
        """, [wanted])
        for company_id, company, tax_id, tax_name, amount in cr.fetchall():
            cr.execute("""SELECT id FROM account_tax
                           WHERE company_id = %s AND type_tax_use = %s AND active AND amount = %s AND name->>'en_US' = %s
                           ORDER BY id LIMIT 1""", [company_id, wanted, amount, tax_name])
            row = cr.fetchone()
            cr.execute(f"UPDATE res_company SET {field} = %s WHERE id = %s", [row[0] if row else None, company_id])
            _logger.info("Liber 20.0 go-live: %s default %s tax was the %s tax '%s' (id %s); now %s",
                            company, wanted, 'non-' + wanted, tax_name, tax_id, row and row[0] or 'empty')
