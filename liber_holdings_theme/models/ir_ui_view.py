# -*- coding: utf-8 -*-
"""Keep the group websites' edited pages as they were on Odoo 17.

A website whose page was edited in the Website Builder runs on its own copy of that page. At the end of every
module update Odoo 20 attaches each add-on of the updated modules to every such copy (``_create_all_specific_views``).
On Odoo 17 the group's themes never went through that step (they were imported, or installed before the pages were
edited), so the edited pages kept exactly what they had. Run on Odoo 20, the step put the Liber homepage, footer,
header button and header cart on the edited pages of every website (Roger Brown's "Schedule Call" header button
became "Request a Quote"), and the RBC and Tooling Components product pages on Roger Brown's product page.

The copies that this step creates for the group's themes are therefore taken off again right after it:
* Liber design add-ons (liber_holdings_theme) on every website: they were never on an edited page on 17.
* A sibling theme's add-ons (RBC Industrial, Tooling Components, Globe Electric) on another company's website.
A theme's own add-ons still reach its own website, the 17 shop and product page features restored for every website
(GROUP_WIDE_KEYS) reach every edited page, and copies made by editing a page are never touched.

The two Liber homepages are also given back their Odoo 17 text when an instance shows Odoo's empty default homepage
there instead (a database where a website or theme update replaced the edited homepage with the default one).
A homepage that has any content of its own is never touched.
"""
import logging

from lxml import etree

from odoo import api, models
from odoo.tools import file_open

_logger = logging.getLogger(__name__)

# Group modules whose add-ons are kept off edited pages, with the website flag of the company that owns them.
# liber_holdings_theme has no owner: its add-ons never go on an edited page.
GROUP_ADDON_OWNERS = {
    'liber_holdings_theme': (),
    'rbc_industrial_theme': ('x_rbc_theme_active',),
    'rbc_interchange_rfq': ('x_rbc_theme_active',),
    'tooling_components_theme': ('x_tc_theme_active',),
    'liber_site_patches': ('x_tc_theme_active',),
    'globe_electric_theme': ('x_globe_theme_active',),
}

# Odoo 17 shop and product page features that Odoo 20 dropped, restored by liber_holdings_theme for every website:
# they belong on edited pages too (on 17 they were part of Odoo's own pages).
GROUP_WIDE_KEYS = (
    'liber_holdings_theme.shop_layout_mode',
    'liber_holdings_theme.product_short_description',
    'liber_holdings_theme.product_share_buttons',
)

# Odoo 17 homepages of the Liber websites, taken from the 17 database (website page "/")
LIBER_ORIGINAL_HOMEPAGES = {
    'industrial': 'liber_holdings_theme/data/original_homepages/liber_industrial.xml',
    'holdings': 'liber_holdings_theme/data/original_homepages/liber_holdings.xml',
}


def _wrap_is_empty(arch):
    """True when the page body (#wrap) holds nothing: Odoo's default empty homepage."""
    try:
        root = etree.fromstring(arch.encode() if isinstance(arch, str) else arch)
    except etree.XMLSyntaxError:
        return False
    wraps = root.xpath('//*[@id="wrap"]')
    if not wraps:
        return False
    wrap = wraps[0]
    return not len(wrap) and not (wrap.text or '').strip()


class IrUiView(models.Model):
    _inherit = 'ir.ui.view'

    @api.model
    def _liber_misplaced_addon_copies(self, min_id=0):
        """Website copies of the group themes' add-ons that do not belong on that website's edited page.
        Only extension copies that have a generic counterpart (the ones Odoo derives from a module view)."""
        View = self.sudo().with_context(active_test=False)
        domain = [('website_id', '!=', False), ('inherit_id', '!=', False), ('id', '>', min_id)]
        prefixes = [('key', '=like', module + '.%') for module in GROUP_ADDON_OWNERS]
        domain += ['|'] * (len(prefixes) - 1) + prefixes
        copies = View.search(domain)
        if not copies:
            return copies
        generic_keys = set(View.search([('key', 'in', copies.mapped('key')), ('website_id', '=', False)]).mapped('key'))
        Website = self.env['website']
        misplaced = View.browse()
        for copy in copies:
            if copy.key not in generic_keys or copy.key in GROUP_WIDE_KEYS:
                continue
            flags = [f for f in GROUP_ADDON_OWNERS[copy.key.split('.', 1)[0]] if f in Website._fields]
            if not any(copy.website_id[f] for f in flags):
                misplaced |= copy
        return misplaced

    @api.model
    def _liber_remove_misplaced_addon_copies(self, min_id=0):
        copies = self._liber_misplaced_addon_copies(min_id)
        removed = ['%s on %s' % (v.key, v.website_id.name) for v in copies]
        if copies:
            copies.with_context(no_cow=True).unlink()
            _logger.info("Liber: kept the Odoo 17 edited pages, removed add-on copies %s", removed)
        return removed

    @api.model
    def _liber_original_design_websites(self):
        return self.env['website'].sudo().search([]).filtered(lambda w: 'liber' in (w.name or '').lower())

    @api.model
    def _liber_restore_original_homepages(self):
        restored = []
        Page = self.env['website.page'].sudo().with_context(active_test=False)
        for website in self._liber_original_design_websites():
            name = (website.name or '').lower()
            path = LIBER_ORIGINAL_HOMEPAGES['industrial' if 'industrial' in name else 'holdings']
            url = website.homepage_url or '/'
            page = Page.search([('url', '=', url), ('website_id', '=', website.id)], limit=1) \
                or Page.search([('url', '=', url), ('website_id', '=', False)], limit=1)
            view = page.view_id
            if not view or not _wrap_is_empty(view.with_context(lang=None).arch_db or ''):
                continue
            with file_open(path) as f:
                arch = f.read()
            # Website context: a generic homepage gets its own copy for this website (Odoo's copy on write);
            # arch_updated keeps later website or theme updates from replacing the restored text again.
            view.with_context(website_id=website.id, lang=None).write({'arch': arch, 'arch_updated': True})
            restored.append(website.name)
        if restored:
            _logger.info("Liber: restored the Odoo 17 homepage on %s", restored)
        return restored

    def _create_all_specific_views(self, processed_modules):
        self.env.cr.execute("SELECT COALESCE(MAX(id), 0) FROM ir_ui_view")
        last_id = self.env.cr.fetchone()[0]
        super()._create_all_specific_views(processed_modules)
        # only the copies this step has just created; copies made by editing a page stay
        self._liber_remove_misplaced_addon_copies(min_id=last_id)
        self._liber_restore_original_homepages()
