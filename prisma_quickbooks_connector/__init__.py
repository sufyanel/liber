from . import controllers
from . import models
from . import wizard

FEATURE_GROUPS = ['group_qbo_reports', 'group_qbo_technical']


def switch_features_on(env):
    """Every feature starts on; Settings > QuickBooks > Features turns them off."""
    user = env.ref('prisma_quickbooks_connector.group_qbo_user')
    for xmlid in FEATURE_GROUPS:
        user._apply_group(env.ref(f'prisma_quickbooks_connector.{xmlid}'))


def post_init_hook(env):
    switch_features_on(env)


def uninstall_hook(env):
    """Revoke the access of every connected QuickBooks company, so nothing stays open at Intuit."""
    connections = env['qbo.connection'].sudo().with_context(active_test=False).search([('state', '=', 'connected')])
    for connection in connections:
        try:
            connection.action_disconnect()
        except Exception:  # uninstalling must go on even if Intuit cannot be reached
            pass
