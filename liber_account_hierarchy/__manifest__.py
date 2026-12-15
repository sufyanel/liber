{
    "name": "Liber: Chart of Accounts Hierarchy",
    "version": "20.0.1.1.0",
    "category": "Accounting",
    "summary": "Replaces the third-party account_parent module: links Liber's dotted account codes "
               "into Odoo's native parent account hierarchy (Odoo 18+).",
    "description": """
Odoo 18+ has a native parent account on the chart of accounts (``account.account.parent_id``) and
shows the chart as a hierarchy. ``account_parent`` (O4ODOO, Odoo 17) is therefore retired.

The upgrade kept Liber's header accounts ("01 Asset", "01.1 Current Assets", "01.1.100 Cash & CE"...)
as off-balance accounts but without links. This module links every account to its header:

* ``01.1.100`` (last segment ending in 00) heads ``01.1.1xx``;
* ``01.1`` heads ``01.1.*``; ``01`` heads ``01.*``;
* the longest matching header wins, per company; existing links are kept.

Run again any time from *Accounting > Configuration > Rebuild Account Hierarchy*.
""",
    "author": "Axiom World",
    "website": "https://axiomworld.net",
    "license": "LGPL-3",
    "depends": ["account"],
    "data": ["data/actions.xml"],
    "post_init_hook": "post_init_hook",
    "installable": True,
}
