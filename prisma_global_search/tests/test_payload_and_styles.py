"""The screen follows the theme of Odoo, and asks for nothing that is never sent."""
import re

from odoo.tests import TransactionCase, tagged
from odoo.tools.misc import file_open

SOURCE = "prisma_global_search/static/src/"


def read(path):
    with file_open(SOURCE + path) as source:
        return source.read()


@tagged("post_install", "-at_install")
class TestPayloadAndStyles(TransactionCase):

    def test_colours_come_from_the_theme(self):
        styles = re.sub(r"//[^\n]*|/\*.*?\*/", "", read("scss/search_command_items.scss"), flags=re.DOTALL)
        self.assertFalse(re.findall(r"#[0-9a-fA-F]{3,8}\b|\brgba?\(\s*\d", styles))
        self.assertNotIn("--bs-", styles, "Odoo has no variables with this prefix")
        self.assertNotIn("o_dark_theme", styles, "dark mode is another bundle, not a class")

    def test_templates(self):
        for name in ("search_command_items.xml", "icon_field.xml"):
            template = read("xml/" + name)
            self.assertFalse(re.findall(r"style=\"[^\"]*(?:color|background)", template), name)
            self.assertNotIn("\u2014", template, name)

    def test_the_preview_shows_what_is_sent(self):
        used = set(re.findall(r"this\.currentDetail\.(\w+)", read("xml/search_command_items.xml")))
        partner = self.env["res.partner"].create({"name": "Payload"})
        detail = self.env["global.search.manager"].get_document_details("res.partner", partner.id)
        self.assertGreater(len(used), 10)
        self.assertFalse(used - set(detail))

    def test_the_flow_shows_what_is_sent(self):
        used = set(re.findall(r"\bnode\.(\w+)", read("xml/search_command_items.xml")))
        partner = self.env["res.partner"].create({"name": "Payload"})
        chain = self.env["global.search.manager"].get_document_chain("res.partner", partner.id)
        # Added in the browser.
        self.assertFalse(used - set(chain["nodes"][0]) - {"index", "isShown"})
