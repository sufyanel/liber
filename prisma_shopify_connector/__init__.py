from . import models
from . import controllers
from . import wizard
from . import report


def uninstall_hook(env):
    """Remove the Shopify settings kept as system parameters."""
    env['ir.config_parameter'].sudo().search([('key', '=like', 'prisma_shopify.%')]).unlink()
