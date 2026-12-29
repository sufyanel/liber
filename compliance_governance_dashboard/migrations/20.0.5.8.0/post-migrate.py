"""Liber Holdings: Odoo's 17 -> 20 database upgrade emptied this module's groups (the members were attached to
records without xml id). Restore the members as they were in 17.0, matched by login. Only adds people that are
missing; never removes anyone."""
import logging

from odoo import api, SUPERUSER_ID

_logger = logging.getLogger(__name__)

MANAGERS = ['dale@mail.liberholdings.com', 'aleem.ahmad@axiomworld.net', 'sarah@mail.toolingcomponent.com']
VIEWERS = MANAGERS + ['carlos@mail.rbc-industrial.com', 'nicole@mail.liberholdings.com']


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    viewer = env.ref('compliance_governance_dashboard.group_compliance_auditor', raise_if_not_found=False)
    manager = env.ref('compliance_governance_dashboard.group_compliance_manager', raise_if_not_found=False)
    Users = env['res.users'].with_context(active_test=False)
    for group, logins in ((viewer, VIEWERS), (manager, MANAGERS)):
        if not group:
            continue
        missing = Users.search([('login', 'in', logins)]) - group.user_ids
        if missing:
            group.write({'user_ids': [(4, u.id) for u in missing]})
            _logger.info("Compliance: added %s to group %s", missing.mapped('login'), group.name)
