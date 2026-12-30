from urllib.parse import parse_qs

from lxml import etree

from odoo.exceptions import AccessError
from odoo.tests import TransactionCase, tagged
from odoo.tests.common import new_test_user

MODULE = "prisma_global_search"


@tagged("post_install", "-at_install")
class TestSettingsPage(TransactionCase):
    """Everything an administrator sets is on Settings > Global Search."""

    def _page(self):
        arch = etree.fromstring(self.env["res.config.settings"].get_view(view_type="form")["arch"])
        return arch.xpath("//app[@name='%s']" % MODULE)[0]

    def test_every_list_opens_from_the_page(self):
        opened = {int(button.get("name")) for button in self._page().xpath(".//button[@type='action']")}
        for name in ("tiles", "questions", "financial_report", "provider_config"):
            self.assertIn(self.env.ref("%s.action_global_search_%s" % (MODULE, name)).id, opened)

    def test_every_setting_is_on_the_page(self):
        shown = {field.get("name") for field in self._page().xpath(".//field")}
        settings = {name for name in self.env["res.config.settings"]._fields if name.startswith("global_search_")}
        self.assertEqual(shown, settings)

    def test_nothing_is_left_under_technical(self):
        data = self.env["ir.model.data"].search([("module", "=", MODULE), ("model", "=", "ir.ui.menu")])
        menus = self.env["ir.ui.menu"].browse(data.mapped("res_id"))
        root = self.env.ref("%s.menu_global_search_root" % MODULE)
        # Everything is in the app itself, for administrators only; nothing under Technical.
        self.assertTrue(all(menu.parent_path.startswith(root.parent_path) for menu in menus))
        self.assertEqual(root.group_ids, self.env.ref("base.group_system"))

    def test_limits_are_saved(self):
        self.env["res.config.settings"].create({
            "global_search_max_results_per_provider": 7,
            "global_search_max_results": 40,
        }).execute()
        config = self.env["global.search.manager"]._settings()
        self.assertEqual((config["max_results_per_provider"], config["max_results"]), (7, 40))

    def test_a_tile_switched_off_can_be_switched_on_again(self):
        action = self.env.ref("%s.action_global_search_tiles" % MODULE)._get_action_dict()
        tile = self.env["global.search.rule.config"].search([("kind", "=", "attention")], limit=1)
        tile.active = False
        self.assertIn("'active_test': False", action["context"])
        self.assertIn(tile, self.env["global.search.rule.config"].with_context(active_test=False).search(
            [("kind", "=", "attention")]))

    def test_ask_help_opens_an_email(self):
        action = self.env.ref("%s.action_global_search_ask_help" % MODULE)
        for name in ("tile", "question"):
            arch = self.env["global.search.rule.config"].get_view(
                self.env.ref("%s.view_global_search_%s_list" % (MODULE, name)).id, "list")["arch"]
            button = etree.fromstring(arch).find("header/button")
            self.assertEqual((button.get("name"), button.get("display")), (str(action.id), "always"))
        url = self.env["global.search.ask.help"].create({
            "topic": "tile", "message": "Repairs & parts\n100% waiting"}).action_write_email()["params"]["url"]
        address, query = url.split("?")
        self.assertEqual(address, "mailto:info@prismaconsults.com")
        body = parse_qs(query)["body"][0]
        self.assertTrue(body.startswith("Repairs & parts\r\n100% waiting"))
        self.assertIn("A tile on the start screen", body)

    def test_only_administrators_ask_help(self):
        Ask = self.env["global.search.ask.help"]
        user = new_test_user(self.env, "asks_for_help", groups="base.group_user")
        with self.assertRaises(AccessError):
            Ask.with_user(user).create({"message": "Hello"})
        admin = new_test_user(self.env, "answers_for_help", groups="base.group_user,base.group_erp_manager")
        ask = Ask.with_user(admin).create({"message": "Hello"})
        self.assertEqual(ask.topic, "other")
        self.assertEqual(ask.action_write_email()["tag"], "global_search_write_email")
