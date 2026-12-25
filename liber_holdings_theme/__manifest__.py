# -*- coding: utf-8 -*-
{
    "name": "Liber Holdings Website Theme",
    "summary": "Enterprise Corporate Theme & RFQ Technical Catalog for Liber Holdings Group",
    "description": """
        Custom enterprise website theme for Liber Holdings group:
        - View-only catalog on Liber Holdings: no prices or cart; catalog URLs of products sold by a subsidiary redirect (301) there and stay out of sitemap.xml
        - Centralized Request for Quote (RFQ) workflow connected to CRM lead generation
        - Dedicated /quote-received confirmation page and error-free form redirection
        - Showcase for Family of Operating Companies (RBC Industrial, Tooling Components, Globe Electric Supply)
        - Dedicated 'Brands We Represent' portfolio page
        - Company History and Vendor Credibility hub (Est. 2016, heritage since 1946)
        - Clean blog UI with suppressed duplicate title headers and hidden author metadata
        - Full compatibility with sibling themes (RBC Industrial and Tooling Components)
        - Scoped Liber Holdings visual identity (Liber Red #B8322A / Charcoal #1A1C1E)
    """,
    "category": "Website/Website",
    "license": "LGPL-3",
    "version": "20.0.2.5.4",
    "author": "Axiom World",
    "website": "https://www.liberholdings.com",
    "depends": [
        "website",
        "website_blog",
        "website_sale",
        "website_crm",
        "web",
        "sale",
        "sale_management",
        "purchase",
        "account",
        "contacts",
        "mail",
        "liber_studio_customizations",
    ],
    "data": [
        "data/menu_liber_tools.xml",
        "data/product_tag_data.xml",
        "data/website_data.xml",
        "views/templates_header.xml",
        "views/templates_footer.xml",
        "views/templates_homepage.xml",
        "views/templates_brands.xml",
        "views/templates_shop.xml",
        "views/templates_product.xml",
        "views/templates_quote.xml",
        "views/templates_blog.xml",
        "views/templates_seo.xml",
        "views/templates_catalog.xml",
        "views/templates_shop_layout.xml",
        "views/templates_portal_menu.xml",
        "data/about_timeline.xml",
        "data/company_links.xml",
        "data/assets_rebuild.xml",
        "data/diagnose_quote.xml",
        "data/diagnose_portal.xml",
        "data/speed_check.xml",
        "data/public_user_companies.xml",
        "data/sign_in_visible.xml",
        "data/customer_companies.xml",
        "merged/login_aliases/data/model.xml",
        "merged/login_aliases/data/name_email.xml",
        "merged/login_aliases/data/make_main.xml",
        "merged/login_aliases/views/views.xml",
        "merged/login_aliases/data/diagnose.xml",
        "merged/portal_documents/data/actions.xml",
        "merged/portal_documents/views/templates.xml",
        "merged/product_translate_es/data/model.xml",
        "merged/product_translate_es/views/views.xml",
        "merged/product_translate_es/data/actions.xml",
        "merged/pricelist_sync/data/model.xml",
        "merged/pricelist_sync/data/actions.xml",
        "merged/pricelist_sync/views/views.xml",
        "merged/email_templates/data/audit.xml",
        "data/zz_remove_tx_hub.xml",
        'security/ir.access.csv',
        'views/res_config_settings_views.xml',
    ],
    "assets": {
        "web.assets_backend": [
            "liber_holdings_theme/static/src/js/backend/website_preview_unload_fix.js",
        ],
        "web.assets_frontend": [
            "liber_holdings_theme/static/src/css/theme.css",
            "liber_holdings_theme/static/src/css/catalog.css",
            "liber_holdings_theme/static/src/js/theme.js",
            "liber_holdings_theme/static/src/css/shop_layout.css",
            "liber_holdings_theme/static/src/js/shop_layout.js",
        ],
    },
    "images": [
        "home.png",
        "shop.png",
    ],
    "post_init_hook": "post_init_hook",
    "installable": True,
    "application": True,
}
