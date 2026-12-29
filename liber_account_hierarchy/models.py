from odoo import api, models

from .hierarchy import build_account_hierarchy


class AccountAccount(models.Model):
    _inherit = 'account.account'

    @api.model
    def _liber_build_hierarchy(self):
        self.env['account.account'].check_access('write')
        return build_account_hierarchy(self.env)
