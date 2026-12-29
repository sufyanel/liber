from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestLiber17Parity(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.holdings = cls.env["website"].create({"name": "Liber Holdings (test)"})
        cls.other = cls.env["website"].create({"name": "Other company (test)"})
        cls.product = cls.env["product.template"].create({
            "name": "Liber parity bearing", "list_price": 12.5, "is_published": True, "sale_ok": True})

    def _price(self, website):
        product = self.product.with_context(website_id=website.id)
        mapping = {"search_item_metadata": {"display_currency": website.currency_id}}
        # the parts of combination_info that the price rendering reads (outside a request)
        return product._search_render_results_prices(mapping, {"price": product.list_price, "hide_price": False})

    def test_search_results_hide_prices_on_liber_holdings_only(self):
        self.assertIsNone(self._price(self.holdings), "Liber Holdings is RFQ-only: no price in search results")
        self.assertTrue(self._price(self.other), "other websites keep the price")

    def test_addon_copies_kept_off_edited_pages(self):
        """A Liber design add-on that Odoo attaches to another website's edited page is taken off again;
        the 17 features restored for every website stay."""
        View = self.env["ir.ui.view"]
        footer = self.env.ref("website.footer_custom")
        edited = footer.with_context(website_id=self.other.id)
        edited.write({"arch": footer.arch})  # editing the page gives the website its own copy
        copy_parent = View.search([("key", "=", footer.key), ("website_id", "=", self.other.id)])
        self.assertTrue(copy_parent)
        liber_footer = self.env.ref("liber_holdings_theme.footer_liber")
        stray = liber_footer.copy({"inherit_id": copy_parent.id, "website_id": self.other.id, "key": liber_footer.key})
        share = self.env.ref("liber_holdings_theme.product_share_buttons")
        kept = share.copy({"website_id": self.other.id, "key": share.key})
        View._liber_remove_misplaced_addon_copies()
        self.assertFalse(stray.exists(), "Liber footer must not sit on another website's edited footer")
        self.assertTrue(kept.exists(), "the restored share buttons belong on every website")
