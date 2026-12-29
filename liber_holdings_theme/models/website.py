# -*- coding: utf-8 -*-
from odoo import api, fields, models


class Website(models.Model):
    _inherit = "website"

    # Sibling themes each raise their own flag on the website they style.
    # Liber is the base layer, so a website belongs to Liber when no sibling
    # has claimed it. Computed as superuser so a public visitor can read it.
    LIBER_SIBLING_FLAGS = (
        "x_rbc_theme_active",
        "x_tc_theme_active",
        "x_globe_theme_active",
    )

    is_liber_site = fields.Boolean(
        string="Liber Holdings styling",
        compute="_compute_is_liber_site",
        compute_sudo=True,
        help="True when no sibling theme has claimed this website. Convenience for code; the templates use an import-safe check so they also work when the module is installed through Apps > Import Module, which strips Python.",
    )

    @api.depends(lambda self: [f for f in self.LIBER_SIBLING_FLAGS if f in self._fields])
    def _compute_is_liber_site(self):
        flags = [f for f in self.LIBER_SIBLING_FLAGS if f in self._fields]
        for website in self:
            website.is_liber_site = not any(website[f] for f in flags)

    # Liber Industrial is told apart by its name or domain, never by its record id, so the
    # same code works on any database: this trial, a staging copy or production.
    def _liber_is_industrial_site(self):
        self.ensure_one()
        name = (self.name or "").lower()
        domain = (self.domain or "").lower()
        return ("liber" in name and "industrial" in name) or "liberindustrial" in domain

    def _liber_first_page_url(self, candidates, fallback):
        """First of the given URLs that has a published page on this website (or a shared one).
        Links are built from what exists in this database, so a page that a site does not have
        is never linked. Looked up once per request and website."""
        self.ensure_one()
        from odoo.http import request
        key = (self.id, tuple(candidates), fallback)
        cache = None
        if request:
            cache = getattr(request, "_liber_page_url_cache", None)
            if cache is None:
                cache = {}
                try:
                    request._liber_page_url_cache = cache
                except Exception:
                    cache = None
        if cache is not None and key in cache:
            return cache[key]
        pages = self.env["website.page"].sudo().search_read(
            [("url", "in", list(candidates)), ("website_id", "in", [self.id, False]), ("is_published", "=", True)],
            ["url"],
        )
        found = {p["url"] for p in pages}
        url = next((u for u in candidates if u in found), fallback)
        if cache is not None:
            cache[key] = url
        return url

    def _liber_contact_url(self):
        return self._liber_first_page_url(("/contactus", "/contact-us", "/contact"), "/contactus")

    def _liber_quote_url(self):
        """Liber sites use /request-quote, the sibling themes /quote; whichever this site really has."""
        order = ("/request-quote", "/quote") if self.is_liber_site else ("/quote", "/request-quote")
        return self._liber_first_page_url(order, self._liber_contact_url())

    def _liber_is_holding_website(self):
        """Liber Holdings itself (not a sibling, not Liber Industrial). Same rule as the controller."""
        from ..controllers.main import _liber_is_holding_website
        return _liber_is_holding_website(self)

    def rule_is_enumerable(self, rule):
        """Backstop for the live /sitemap.xml 500 (Dale, 17 + 24 Sep 2026): a controller override in another module
        that lacks @http.route() becomes a functools.partial without original_endpoint, and Odoo's check raised
        AttributeError, killing the whole sitemap on all four sites. Such a route is now skipped instead."""
        try:
            return super().rule_is_enumerable(rule)
        except AttributeError:
            return False

    def _enumerate_pages(self, query_string=None, force=False, **kwargs):  # Odoo 20 adds ignore_custom_homepage
        """Keep the catalog out of the Liber Holdings sitemap.xml (Dale, 9 Oct 2026); other websites unchanged."""
        holding = self._liber_is_holding_website()
        # Globe Electric's catalog is view-only and must not be indexed (Dale, 14 Oct 2026)
        globe = "x_globe_theme_active" in self._fields and bool(self.x_globe_theme_active)
        for page in super()._enumerate_pages(query_string=query_string, force=force, **kwargs):
            if (holding or globe) and (page.get("loc") or "").startswith("/shop"):
                continue
            yield page


LIBER_DESIGN_ASSETS = (
    'liber_holdings_theme/static/src/css/theme.css',
    'liber_holdings_theme/static/src/css/catalog.css',
    'liber_holdings_theme/static/src/js/theme.js',
)


class WebsiteLiberDesign(models.Model):
    _inherit = 'website'

    liber_design = fields.Boolean(
        string="Liber design stylesheet",
        compute='_compute_liber_design', inverse='_inverse_liber_design',
        help="Loads Liber's theme stylesheets and scripts (red design, sticky header, catalog styling) on this "
             "website, as on Odoo 17 where they loaded on every website. Untick to switch them off here. "
             "Only affects websites styled by Liber (not RBC, Tooling Components or Globe, which have their own).")

    def _liber_design_removals(self):
        return self.env['ir.asset'].sudo().with_context(active_test=False).search([
            ('website_id', 'in', self.ids), ('directive', '=', 'remove'),
            ('bundle', '=', 'web.assets_frontend'), ('path', 'in', LIBER_DESIGN_ASSETS)])

    def _compute_liber_design(self):
        removed = self._liber_design_removals().filtered('active').mapped('website_id')
        for website in self:
            website.liber_design = website not in removed

    def _inverse_liber_design(self):
        Asset = self.env['ir.asset'].sudo()
        for website in self:
            removals = website._liber_design_removals()
            if website.liber_design:
                removals.unlink()
            elif not removals.filtered('active'):
                removals.unlink()
                Asset.create([{
                    'name': 'Liber design off: %s' % path.rsplit('/', 1)[-1],
                    'bundle': 'web.assets_frontend', 'directive': 'remove', 'path': path,
                    'website_id': website.id, 'sequence': 99,
                } for path in LIBER_DESIGN_ASSETS])


class ResConfigSettings(models.TransientModel):
    _inherit = 'res.config.settings'

    liber_design = fields.Boolean(related='website_id.liber_design', readonly=False)
