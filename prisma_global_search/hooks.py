from .models.search_indexes import check_text_search_support, drop_indexes
from .models.search_manager import PARAM_PREFIX, SETTINGS


def post_init_hook(env):
    """Set the search up for the apps of this database."""
    params = env["ir.config_parameter"].sudo()
    for name, (default, _lowest, _highest) in SETTINGS.items():
        # Listed under System Parameters, so that administrators find them.
        if params.get_str(PARAM_PREFIX + name, None) is None:
            params.set_str(PARAM_PREFIX + name, default)
    env["global.search.financial.report"]._create_shipped()
    env["global.search.preset.service"]._sync_presets()
    check_text_search_support(env)
    # The job builds the indexes: here they would hold up everyone who saves.
    env["global.search.preset.service"]._schedule_sync()


def uninstall_hook(env):
    env["global.search.open.amount"]._forget_removed()
    drop_indexes(env)
    env["ir.config_parameter"].sudo().search([]).filtered(
        lambda param: param.key.startswith(PARAM_PREFIX)).unlink()
