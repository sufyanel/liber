from urllib.parse import quote

from odoo import _, fields, models
from odoo.modules.module import get_manifest
from odoo.release import version as odoo_version

HELP_EMAIL_PARAM = "prisma_global_search.help_email"
DEFAULT_HELP_EMAIL = "info@prismaconsults.com"


def help_email(env):
    return env["ir.config_parameter"].sudo().get_str(HELP_EMAIL_PARAM) or DEFAULT_HELP_EMAIL


class GlobalSearchAskHelp(models.TransientModel):
    """A question about setting up the search. Nothing is sent from here: it opens an
    email in the person's own mail program, to read and change before sending."""
    _name = "global.search.ask.help"
    _description = "Ask for Help"

    topic = fields.Selection(
        [("tile", "A tile on the start screen"), ("question", "A question people can type"),
         ("other", "Something else")],
        string="About", default="other", required=True,
    )
    message = fields.Text(string="What Do You Need?")
    email = fields.Char(string="Or Write To", default=lambda self: help_email(self.env), readonly=True)

    def action_write_email(self):
        self.ensure_one()
        topic = dict(self._fields["topic"]._description_selection(self.env))[self.topic]
        module = get_manifest("prisma_global_search").get("version", "")
        body = "\n".join([
            self.message or "", "", "--", _("About: %s", topic),
            _("Global Search %(module)s on Odoo %(odoo)s", module=module, odoo=odoo_version),
        ])
        return {
            "type": "ir.actions.client",
            "tag": "global_search_write_email",
            "params": {"url": "mailto:%s?subject=%s&body=%s" % (
                self.email or help_email(self.env), quote(_("Help with Global Search")), quote(body.replace("\n", "\r\n")))},
        }
