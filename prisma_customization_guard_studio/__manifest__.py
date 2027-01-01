{
    "name": "Customization Guard for Studio",
    "version": "20.0.1.0.0",
    "category": "Administration",
    "summary": "Unlock once when opening Odoo Studio, see your changes and lock again from inside Studio",
    "description": "Installs by itself with Customization Guard when Odoo Studio is installed.",
    "author": "Prisma Consulting",
    "website": "https://www.prismaconsults.com",
    "support": "ceo@prismaconsults.com",
    "license": "OPL-1",
    "depends": ["prisma_customization_guard", "web_studio"],
    "assets": {
        "web.assets_backend": [
            "prisma_customization_guard_studio/static/src/guard_studio.js",
            "prisma_customization_guard_studio/static/src/guard_studio.xml",
            "prisma_customization_guard_studio/static/src/guard_studio.scss",
        ],
    },
    "installable": True,
    "auto_install": True,
}
