from .hierarchy import build_account_hierarchy


def post_init_hook(env):
    build_account_hierarchy(env)

from . import models  # noqa: E402
