{
    "name": "RBC Part Interchange RFQ fix",
    "summary": "Fixes the RBC Part Interchange pilot (/part-interchange): Google browser-error retry, lead title and owner",
    "description": """
Imported from Apps > Import Module. On import it changes only the pilot page (view 7451, /part-interchange,
unpublished) after saving a backup of it:

- Google's check runs in a hidden frame of a plain page from the same site, so other scripts on the RBC pages (tag manager, chat widget, a second reCAPTCHA) cannot break it; Odoo's own method is kept as fallback, up to three tries (Google's "browser-error" was the cause seen in the server log)
- the lead title follows the part number: "QA — RBC Interchange — 2BK100QT"
- the lead owner is Carlos Ramirez, with his sales team
- the Check part lookup and the rest of the page stay as they are

Nothing else is touched: reCAPTCHA settings and threshold, other pages and websites, Tooling Components,
the theme layout. Undo: view 7451 > Action > "RBC pilot: restore original form".
    """,
    "category": "Website/Website",
    "license": "LGPL-3",
    "version": "20.0.3.2.0",
    "author": "Axiom World",
    "depends": ["website_crm", "google_recaptcha"],
    "data": [
        "views/pilot_script.xml",
        "data/actions.xml",
    ],
    "installable": True,
    "application": False,
}
