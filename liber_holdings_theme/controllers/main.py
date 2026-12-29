# -*- coding: utf-8 -*-
import logging
import traceback

import odoo
from odoo import fields, http
from odoo.exceptions import AccessDenied
from odoo.http import request
from odoo.addons.website_sale.controllers.main import WebsiteSale
from odoo.addons.website_sale.controllers.cart import Cart


# Websites claimed by a sibling theme (RBC Industrial, Tooling Components).
LIBER_SIBLING_FLAGS = (
    "x_rbc_theme_active",
    "x_tc_theme_active",
    "x_globe_theme_active",
)


def _liber_is_sibling(website):
    return bool(website) and any(f in website._fields and website[f] for f in LIBER_SIBLING_FLAGS)


def _liber_sibling_page():
    """A website that defines its own page for this URL keeps it: the Liber controller only answers where the
    site has no page of its own. On 17.0 the theme was an imported module (no Python), so every site already
    got its own page there (e.g. the Liber Holdings brand tiles on /brands); this keeps Odoo 20 the same."""
    # A 301/302 redirect set up for this URL on this website wins, as on 17.0 where Odoo applied it before any
    # theme page existed (RBC Industrial sends /quote to /contactus, Globe Electric /brands to /manufacturers).
    rewrite = request.env["ir.http"]._serve_redirect()
    if rewrite and rewrite.url_to and rewrite.redirect_type in ("301", "302"):
        return request.redirect(rewrite.url_to, code=int(rewrite.redirect_type))
    page = request.env["website.page"].sudo().search(
        [("url", "=", request.httprequest.path), ("website_id", "=", request.env.website.id)], limit=1)
    return (request.env["ir.http"]._serve_page() or False) if page else False


def _liber_safe_render(template, values, label):
    """Render eagerly so a failure is caught here: the visitor gets a working fallback quote form instead of a
    bare "500: Internal Server Error", and the exact error is stored for "Liber: diagnose /quote"."""
    try:
        return request.make_response(request.render(template, values, lazy=False))
    except Exception:
        tb = traceback.format_exc()
        _logger.exception("Liber %s failed on website %s", label, request.env.website.id)
        try:
            request.env.cr.rollback()
        except Exception:
            pass
        try:
            with odoo.modules.registry.Registry(request.env.cr.dbname).cursor() as cr2:
                env2 = odoo.api.Environment(cr2, odoo.SUPERUSER_ID, {})
                env2["ir.config_parameter"].set_str(
                    "liber_holdings_theme.last_quote_error",
                    "%s | website %s | %s\n%s" % (fields.Datetime.now(), request.env.website.id, request.httprequest.full_path, tb[-6000:]))
        except Exception:
            pass
        try:
            return request.make_response(request.render("liber_holdings_theme.quote_page_fallback", {}, lazy=False))
        except Exception:
            return request.make_response(
                '<html><body style="font-family:Arial,sans-serif;max-width:640px;margin:40px auto">'
                '<h1>Request a Quote</h1><p>Please email your part numbers and quantities to '
                '<a href="mailto:sales@liberindustrial.com">sales@liberindustrial.com</a> or call '
                '<a href="tel:+18327647979">(832) 764-7979</a>.</p><p><a href="/">Back to home</a></p></body></html>')


def _liber_is_holding_website(website):
    """Liber Holdings itself: a 'Liber' website that no sibling theme claims.
    'Liber Industrial' is a separate operating company and is excluded."""
    name = ((website and website.name) or "").lower()
    return bool(website) and "liber" in name and "industrial" not in name and not _liber_is_sibling(website)


def _liber_is_holding_site():
    """Check if the current website is Liber Holdings (view-only corporate site, no catalog)."""
    return _liber_is_holding_website(request.env.website)


def _liber_catalog_target(product=None, category=None):
    """Where a Liber Holdings catalog URL now points (Dale, 9 Oct 2026: Liber must not show products or
    compete with the subsidiaries in search). A product or category that belongs to RBC Industrial or
    Tooling Components goes to that site, so its ranking passes to the subsidiary; anything else goes to
    the Family of Companies section of the Liber home page."""
    fallback = "/#companies"
    sites = request.env["website"].sudo().search([]).filtered(lambda w: _liber_is_sibling(w) and w.domain)
    if not sites or not (product or category):
        return fallback
    site = request.env["website"]
    if product:
        product = product.sudo()
        if not product.is_published:
            return fallback
        if product.website_id in sites:
            site = product.website_id
        if not site:
            site = (product.public_categ_ids.mapped("website_id") & sites)[:1]
        if not site and product.company_id:
            site = sites.filtered(lambda w: w.company_id == product.company_id)[:1]
        path = "/shop/%s" % request.env["ir.http"]._slug(product)
    else:
        category = category.sudo()
        if category.website_id in sites:
            site = category.website_id
        path = "/shop/category/%s" % request.env["ir.http"]._slug(category)
    if not site:
        return fallback
    return site.domain.rstrip("/") + path


_logger = logging.getLogger(__name__)


class LiberWebsiteSale(WebsiteSale):
    """Disable public checkout on Liber Holdings (vendor & RFQ portal only), while preserving standard sale routes for sibling sites."""

    @http.route(["/quote"], type="http", auth="public", website=True, sitemap=True)
    def liber_request_quote(self, product_id=None, **kw):
        """Dedicated Request a Quote landing page for Liber Holdings."""
        own = _liber_sibling_page()
        if own:
            return own
        product = None
        pid = str(product_id or "").strip()
        if pid.isdigit():
            try:
                product = request.env["product.template"].sudo().browse(int(pid)).exists() or None
            except Exception:  # never let a bad link break the quote form
                product = None
        return _liber_safe_render("liber_holdings_theme.quote_page", {
            "product": product,
            "product_id": product_id,
        }, "/quote")

    @http.route(["/quote-received"], type="http", auth="public", website=True, sitemap=False)
    def liber_quote_received(self, **kw):
        """Dedicated confirmation page for quote requests — prevents 404 tracking error discussed with Dale."""
        own = _liber_sibling_page()
        if own:
            return own
        return _liber_safe_render("liber_holdings_theme.quote_received_page", kw, "/quote-received")

    @http.route(["/brands"], type="http", auth="public", website=True, sitemap=True)
    def liber_brands_page(self, **kw):
        """Brands We Represent portfolio page."""
        own = _liber_sibling_page()
        if own:
            return own
        return request.render("liber_holdings_theme.brands_page", {})

    @http.route("/shop/save_shop_layout_mode", type="jsonrpc", auth="public", website=True)
    def liber_save_shop_layout_mode(self, layout_mode):
        """Grid / list choice of the shop switch (17 route of the same name, dropped by Odoo 20)."""
        if layout_mode in ("grid", "list"):
            request.session["website_sale_shop_layout_mode"] = layout_mode

    # Odoo 20: checkout is ``shop_checkout`` (was ``checkout``); payment keeps its name.
    @http.route()
    def shop_checkout(self, try_skip_step=None, **query_params):
        if _liber_is_holding_site():
            return request.redirect("/quote")
        return super().shop_checkout(try_skip_step=try_skip_step, **query_params)

    @http.route()
    def shop_payment(self, **post):
        if _liber_is_holding_site():
            return request.redirect("/quote")
        return super().shop_payment(**post)


class LiberCart(Cart):
    """Odoo 20 moved the cart to its own controller. Liber Holdings is RFQ-only: no cart, no adding to cart.
    17.0 overrode /shop/cart/update (form post) and /shop/cart/update_json; Odoo 20 adds through
    /shop/cart/add and changes quantities through /shop/cart/update (both JSON-RPC)."""

    @http.route()
    def cart(self, id=None, access_token=None, **post):
        if _liber_is_holding_site():
            return request.redirect("/quote")
        return super().cart(id=id, access_token=access_token, **post)

    @http.route()
    def add_to_cart(self, product_template_id, product_id, quantity, *args, **kwargs):
        if _liber_is_holding_site():
            raise AccessDenied("Purchasing directly on Liber Holdings is disabled. Please submit a Request for Quote.")
        return super().add_to_cart(product_template_id, product_id, quantity, *args, **kwargs)

    @http.route()
    def update_cart(self, line_id, quantity, product_id=None, **kwargs):
        if _liber_is_holding_site():
            raise AccessDenied("Purchasing directly on Liber Holdings is disabled. Please submit a Request for Quote.")
        return super().update_cart(line_id, quantity, product_id=product_id, **kwargs)
