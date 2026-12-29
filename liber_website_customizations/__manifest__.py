{
    "name": "Liber Website Customizations",
    "description": 'Shared website features for the Liber Holdings group: custom snippets (embed code) and a structured-data SEO description on products. See README.md in the module for details.',
    "summary": "This module will help to show custom snippets for website.",
    "category": "Website/Liber Website Customizations",
    "license": "LGPL-3",
    "version": "20.0.1.1.0",
    "author": "Momin Ali | Axiom World",
    "sequence": -1,
    "website_url": "https://axiomworld.net",
    "maintainer": "Axiom World",
    "depends": ["website", "website_sale"],
    "data": ["views/snippets.xml", "views/product_seo_description.xml"],
    "assets": {
        "web.assets_frontend": [
            "liber_website_customizations/static/src/scss/**",
            "liber_website_customizations/static/src/js/embed_code.js",
        ]
    },
    "installable": True,
    "auto_install": False,
    "application": True
}
