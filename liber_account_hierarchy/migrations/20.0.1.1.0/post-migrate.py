"""Second pass: missing section headers, section codes used by posting accounts, numeric-code accounts
placed by type. Existing links are kept."""
from odoo import api, SUPERUSER_ID

from odoo.addons.liber_account_hierarchy.hierarchy import build_account_hierarchy


def migrate(cr, version):
    build_account_hierarchy(api.Environment(cr, SUPERUSER_ID, {}))
