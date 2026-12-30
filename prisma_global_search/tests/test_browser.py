"""The search window and every screen of the app, in a real browser."""
import odoo.tests


@odoo.tests.tagged("post_install", "-at_install")
class TestSearchWindow(odoo.tests.HttpCase):

    def test_search_window(self):
        if "tour_enabled" in self.env["res.users"]._fields:
            self.env.ref("base.user_admin").tour_enabled = False
        self.env["res.partner"].create({"name": "Tourvanta Logistics", "is_company": True, "email": "tour@example.com"})
        self.env["global.search.synonym"].create({"name": "tourmeaning", "synonyms": "tourvanta"})
        self.start_tour("/odoo/action-prisma_global_search.action_global_search_synonym", "prisma_global_search_tour", login="admin", timeout=300)


@odoo.tests.tagged("post_install", "-at_install", "-standard", "global_search_click")
class TestClickEverywhere(odoo.tests.HttpCase):
    """Odoo's click robot on every menu, view and filter of the app
    (run with --test-tags global_search_click)."""

    def test_click_everywhere(self):
        if "tour_enabled" in self.env["res.users"]._fields:
            self.env.ref("base.user_admin").tour_enabled = False
        self.browser_js(
            "/odoo",
            "odoo.loader.modules.get('@web/webclient/clickbot/clickbot_loader')"
            ".startClickEverywhere({ xmlId: 'prisma_global_search.menu_global_search_root', logger: true });",
            "odoo.isReady === true", login="admin", timeout=1200, success_signal="clickbot test succeeded")
