"""1.1 adds feature switches: a database upgraded from 1.0 keeps every feature it had."""
from odoo import SUPERUSER_ID, api

from odoo.addons.prisma_quickbooks_connector import switch_features_on


def migrate(cr, version):
    if version:
        switch_features_on(api.Environment(cr, SUPERUSER_ID, {}))
