"""Names with email: applied once with the new Python logic (afterwards it follows every change on the user)."""
from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    if 'x_login_alias' in env:
        env['res.users'].browse()._liber_sync_name_email()
