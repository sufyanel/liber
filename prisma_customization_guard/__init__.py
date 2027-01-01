from . import models
from . import wizard


def _uninstall_hook(env):
    """Remove the parameters this module stored, so a later install starts clean."""
    env["ir.config_parameter"].sudo().search([("key", "=like", "prisma_customization_guard.%")]).unlink()
