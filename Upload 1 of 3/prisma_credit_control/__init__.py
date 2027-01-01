from . import models
from . import wizard


def _post_init_hook(env):
    """Give every company a starting policy and build the credit files."""
    Policy = env["prisma.credit.policy"]
    for company in env["res.company"].search([]):
        policy = company.prisma_credit_policy_id
        if not policy:
            policy = Policy.search([("company_id", "=", company.id)], limit=1)
        if not policy:
            policy = Policy.create({
                "name": env._("Standard terms"),
                "company_id": company.id,
            })
        company.prisma_credit_policy_id = policy
    env["prisma.credit.account"].sudo()._sync_all_accounts()


def _uninstall_hook(env):
    """Native credit limits on contacts are kept; nothing else to restore."""
