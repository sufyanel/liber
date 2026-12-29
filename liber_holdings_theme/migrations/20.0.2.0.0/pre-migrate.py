"""20.0.2.0.0: Odoo 20 architecture.

- Alternative logins are handled by the sign-in itself (Python), not by the login page template: the two login
  templates are dropped by this update, and any website copy of them made by the old 5-minute job is removed here.
- The 17.0 set-up scripts no longer run on every update. The website copies they attached under custom keys
  ('..._site_<website>') are removed: Odoo 20 attaches the module's views to edited website pages itself (with the
  standard keys), so keeping them would show the additions twice.
- Odoo 20's own portal access already limits customers to their company's documents, so the saved originals of the
  17.0 portal rule change are no longer needed."""
import logging

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    cr.execute(r"""DELETE FROM ir_ui_view
                    WHERE website_id IS NOT NULL
                      AND (key ~ '^liber_holdings_theme_.*_site_[0-9]+$' OR key ~ '^liber_login_aliases.*_site_[0-9]+$')
                RETURNING id, key""")
    rows = cr.fetchall()
    if rows:
        _logger.info("Liber 20.0.2: removed %s website copies made by the old scripts: %s", len(rows), [r[1] for r in rows])
    cr.execute("DELETE FROM ir_config_parameter WHERE key LIKE 'liber.portal\\_rule\\_original.%%'")
