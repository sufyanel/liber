"""Footer "Company History" and "Corporate News" links on sites without those pages.

The Liber footer is also used by other group websites (Liber Industrial etc.),
which have their own website-specific copy of the template in the database.
Those sites have no /about-us or /news page, so the links returned 404.
The module template now falls back to the Liber Holdings site; this applies
the same change to the website-specific copies, which an update leaves alone.
"""
import json
import logging

_logger = logging.getLogger(__name__)

KEY = 'liber_holdings_theme.footer_liber'


def _expr(path):
    return (
        "t-att-href=\"'%s' if website.env['website.page'].sudo().search_count("
        "[('url', '=', '%s'), ('website_id', 'in', [website.id, False])]) "
        "else 'https://www.liberholdings.com%s'\"" % (path, path, path)
    )


def migrate(cr, version):
    cr.execute("SELECT id, arch_db FROM ir_ui_view WHERE key = %s AND website_id IS NOT NULL", [KEY])
    fixed = []
    for view_id, arch in cr.fetchall():
        if not arch:
            continue
        values = arch if isinstance(arch, dict) else json.loads(arch)
        changed = False
        for lang, text in values.items():
            new = text
            for path in ('/about-us', '/news'):
                new = new.replace('href="%s" class="text-light' % path, '%s class="text-light' % _expr(path))
            if new != text:
                values[lang] = new
                changed = True
        if changed:
            cr.execute("UPDATE ir_ui_view SET arch_db = %s WHERE id = %s", [json.dumps(values), view_id])
            fixed.append(view_id)
    _logger.info("Liber 20.0: footer fallback links set on website copies %s", fixed)
