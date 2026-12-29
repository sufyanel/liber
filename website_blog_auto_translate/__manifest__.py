{
    "name": "Website Blog Auto Translate",
    "description": 'Translates blog posts to the website languages (Spanish) with deep-translator, from a button on the post. See README.md in the module for details.',
    "summary": "Machine-translate blog posts on the fly, and translate the existing ones in one run.",
    "category": "Website/Website",
    "license": "LGPL-3",
    "version": "20.0.1.1.0",
    "author": "Axiom World",
    "website_url": "https://axiomworld.net",
    "maintainer": "Axiom World",
    "depends": ["website_blog"],
    # deep-translator comes from the repository requirements.txt; without it the module still installs and
    # auto-translation is switched off (tools.py), so a missing package can never block a database upgrade.
    "data": [
        "data/translate_action.xml",
        "views/blog_views.xml",
        "views/res_config_settings_views.xml",
    ],
    "installable": True,
    "auto_install": False,
    "application": False,
}
