from . import models


def _post_init_hook(env):
    env["stock.warehouse.orderpoint"].sudo().search([])._prisma_refresh_forecast()
