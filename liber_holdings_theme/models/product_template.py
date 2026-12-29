# -*- coding: utf-8 -*-
import json

from odoo import models


class ProductTemplate(models.Model):
    _inherit = "product.template"

    def _search_render_results_prices(self, mapping, combination_info):
        """Liber Holdings is RFQ-only: its search results (search page and search box) show no prices, as on 17
        (database views liber_catalog_no_prices.search_results and .autocomplete, whose anchors Odoo 20 removed)."""
        website = self.env.website
        if website and website._liber_is_holding_website():
            return None
        return super()._search_render_results_prices(mapping, combination_info)

    def _liber_product_json_ld(self, website):
        """Generate structured JSON-LD microdata for product schema."""
        self.ensure_one()
        base = (website.domain or "").rstrip("/") if website else ""
        data = {
            "@context": "https://schema.org/",
            "@type": "Product",
            "name": self.name or "",
            "sku": self.default_code or str(self.id),
            "description": (self.description_sale or self.name or "")[:300],
            "image": f"{base}/web/image/product.template/{self.id}/image_1024",
            "brand": {"@type": "Brand", "name": "Liber"},
            "offers": {
                "@type": "Offer",
                "url": f"{base}{self.website_url}" if website else "",
                "priceCurrency": (
                    website.currency_id.name
                    if website and website.currency_id
                    else "USD"
                ),
                "price": str(self.list_price),
                "availability": "https://schema.org/InStock",
            },
        }
        return json.dumps(data, ensure_ascii=True)
