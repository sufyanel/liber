import odoo.tests


@odoo.tests.tagged('post_install', '-at_install', '-standard', 'recon_click')
class TestReconClickEverywhere(odoo.tests.HttpCase):
    """Odoo's click robot on every menu, view and filter of the app (run with --test-tags recon_click)."""

    def test_click_everywhere(self):
        if 'tour_enabled' in self.env['res.users']._fields:
            self.env.ref('base.user_admin').tour_enabled = False
        self.browser_js('/odoo', "odoo.loader.modules.get('@web/webclient/clickbot/clickbot_loader')"
                        ".startClickEverywhere({ xmlId: 'prisma_reconcile.menu_recon_root', logger: true });",
                        'odoo.isReady === true', login='admin', timeout=1200, success_signal='clickbot test succeeded')
