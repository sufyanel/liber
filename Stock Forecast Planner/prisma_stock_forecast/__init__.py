from . import models


def _post_init_hook(env):
    env["prisma.stock.forecast.line"].sudo()._cron_prisma_refresh()
