import logging

import psycopg2

from odoo import models

from . import search_indexes

_logger = logging.getLogger(__name__)


def _build_after_commit(dbname, missing, unused):
    try:
        search_indexes.build_indexes(dbname, missing, unused)
    except psycopg2.Error as exc:
        _logger.warning("Global Search: indexes not built (%s).", type(exc).__name__)


class IrCron(models.Model):
    _inherit = "ir.cron"

    @classmethod
    def _process_job(cls, db, cron_cr, job):
        """Build the indexes that the job found missing, once Odoo has committed it.

        A build that lets people keep working waits for every open transaction, and
        ``cron_cr`` keeps the job locked until Odoo commits it right after this
        method: inside the job the build would wait for itself. A post-commit hook
        of ``cron_cr`` runs after that commit, so this module never commits."""
        search_indexes.take_changes()
        result = super()._process_job(db, cron_cr, job)
        changes = search_indexes.take_changes()
        if changes:
            missing, unused = changes
            cron_cr.postcommit.add(lambda: _build_after_commit(cron_cr.dbname, missing, unused))
        return result
