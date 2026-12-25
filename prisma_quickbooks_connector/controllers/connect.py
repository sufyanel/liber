import logging

from werkzeug.exceptions import Forbidden

from odoo import _, http
from odoo.http import request

from ..lib.client import QboError, authorize_url, exchange_code

_logger = logging.getLogger(__name__)

FORM_URL = '/odoo/action-prisma_quickbooks_connector.action_qbo_connection/%s'


class QboConnect(http.Controller):

    def _page(self, title, message, connection=None):
        return request.render('prisma_quickbooks_connector.connect_result', {
            'title': title, 'message': message,
            'back_url': FORM_URL % connection.id if connection else '/odoo/action-prisma_quickbooks_connector.'
                                                                    'action_qbo_connection'})

    @http.route('/qbo/connect/start', type='http', auth='user', methods=['GET'], sitemap=False, readonly=False)
    def start(self, connection=None, **_kw):
        if not request.env.user.has_group('prisma_quickbooks_connector.group_qbo_manager'):
            raise Forbidden()
        record = request.env['qbo.connection'].browse(int(connection or 0)).exists()
        if not record:
            return self._page(_('QuickBooks company not found'), _('Open the QuickBooks company and press Connect.'))
        client_id, _secret = record._app_keys()
        config = request.env['qbo.config']
        req = request.env['qbo.connect.request'].sudo().create({'connection_id': record.id})
        url = authorize_url(client_id, config.redirect_url(), req.token, base=config.get('authorize_url'))
        return request.redirect(url, local=False)

    @http.route('/qbo/connect/callback', type='http', auth='user', methods=['GET'], sitemap=False, readonly=False)
    def callback(self, code=None, realmId=None, state=None, error=None, **_kw):  # noqa: N803 - Intuit's names
        req = request.env['qbo.connect.request'].find_open(state)
        if not req or req.user_id != request.env.user:
            return self._page(_('This link has expired'), _('Go back to the QuickBooks company and press Connect '
                                                            'again.'))
        connection = req.connection_id
        if error:
            req.done = True
            message = _('You did not allow the access.') if error == 'access_denied' else error
            return self._page(_('Not connected'), message, connection)
        config = request.env['qbo.config']
        try:
            client_id, secret = connection.sudo()._app_keys()
            answer = exchange_code(code, config.redirect_url(), client_id, secret,
                                   transport=connection._client_transport(), token_url=config.get('token_url'),
                                   timeout=config.get('timeout'))
            connection.sudo().finish_connection(answer, realmId, user=request.env.user)
        except QboError as exc:
            _logger.warning('QuickBooks connection failed: %s', exc)
            return self._page(_('Not connected'), str(exc), connection)
        req.done = True
        return request.redirect(FORM_URL % connection.id)

    @http.route('/qbo/launch', type='http', auth='user', methods=['GET'], sitemap=False)
    def launch(self, **_kw):
        """Launch URL for the Intuit app page: opens the QuickBooks companies in Odoo."""
        return request.redirect('/odoo/action-prisma_quickbooks_connector.action_qbo_connection')

    @http.route('/qbo/disconnect', type='http', auth='public', methods=['GET'], sitemap=False, readonly=False)
    def disconnect(self, realmId=None, **_kw):  # noqa: N803
        """Intuit sends the user here after a disconnect inside QuickBooks. Nothing is trusted from the
        link itself: each matching company tries its token and is marked only when Intuit refuses it."""
        if realmId:
            env = request.env(su=True)
            for connection in env['qbo.connection'].search([('realm_id', '=', str(realmId)),
                                                           ('state', '=', 'connected')]):
                try:
                    connection._refresh_access(force=True)
                except QboError as exc:
                    if exc.kind == 'auth':
                        connection.mark_disconnected_by_intuit()
        return request.render('prisma_quickbooks_connector.connect_result', {
            'title': _('QuickBooks disconnected'),
            'message': _('The app is no longer connected to your QuickBooks company. You can connect again from '
                         'Odoo at any time.'), 'back_url': '/odoo'})
