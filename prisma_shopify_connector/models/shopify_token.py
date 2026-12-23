import logging
import threading

from odoo import api, fields, models
from odoo.modules import module as odoo_module

_logger = logging.getLogger(__name__)

# Tokens refreshed by one worker are shared with the others of this process at once, because
# the database row is written in its own transaction and other transactions may not see it yet.
_CACHE = {}
_LOCK = threading.Lock()


class ShopifyStoreToken(models.Model):
    """Access and refresh token of a store connected through the Shopify app.

    Shopify replaces the refresh token on every refresh, so a new pair is saved in its own
    transaction: a sync job that fails and rolls back must not lose it.
    """
    _name = 'shopify.store.token'
    _description = 'Shopify store token'
    _rec_name = 'store_id'

    store_id = fields.Many2one('shopify.store', required=True, ondelete='cascade', index=True)
    access_token = fields.Char(required=True)
    expires_at = fields.Float(help='Unix time. 0 for a token that does not expire.')
    refresh_token = fields.Char()
    refresh_expires_at = fields.Float()

    _store_unique = models.Constraint('unique(store_id)', 'One token per store.')

    @api.model
    def _key(self, store):
        return (self.env.cr.dbname, store.id)

    @api.model
    def read_for(self, store):
        """(access token, expires at, refresh token) of a store, newest copy first."""
        row = self.sudo().search([('store_id', '=', store.id)], limit=1)
        values = (row.access_token, row.expires_at, row.refresh_token) if row else (False, 0, False)
        with _LOCK:
            cached = _CACHE.get(self._key(store))
        if cached and (not row or cached[1] > (row.expires_at or 0)):
            return cached
        return values

    @api.model
    def save_for(self, store, access_token, expires_at, refresh_token=None, refresh_expires_at=0, new_transaction=True):
        vals = {'access_token': access_token, 'expires_at': expires_at or 0,
                'refresh_token': refresh_token or False, 'refresh_expires_at': refresh_expires_at or 0}
        with _LOCK:
            _CACHE[self._key(store)] = (access_token, expires_at or 0, refresh_token or False)
        if new_transaction and not odoo_module.current_test:
            try:
                with self.env.registry.cursor() as cr:
                    cr.execute("SET LOCAL lock_timeout = '3s'")
                    self._write_row(self.sudo().with_env(self.env(cr=cr, su=True)), store.id, vals)
                return
            except Exception as exc:  # the row is busy in this transaction: save it with this transaction
                _logger.info('Shopify: token of store %s saved with the current transaction (%s)', store.id, exc)
        self._write_row(self.sudo(), store.id, vals)

    @staticmethod
    def _write_row(Model, store_id, vals):
        row = Model.search([('store_id', '=', store_id)], limit=1)
        if row:
            row.write(vals)
        else:
            Model.create(dict(vals, store_id=store_id))

    @api.model
    def forget(self, store):
        with _LOCK:
            _CACHE.pop(self._key(store), None)
        self.sudo().search([('store_id', 'in', store.ids)]).unlink()
