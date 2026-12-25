import logging

import psycopg2

from odoo import SUPERUSER_ID, http
from odoo.http import request

from ..lib.client import parse_webhook, verify_signature
from ..models.import_qbo import ENTITY_NAMES

_logger = logging.getLogger(__name__)


class QboWebhook(http.Controller):

    @http.route('/qbo/webhook', type='http', auth='none', methods=['POST'], csrf=False, sitemap=False,
                save_session=False, readonly=False)
    def receive(self, **_kw):
        body = request.httprequest.get_data()
        signature = request.httprequest.headers.get('intuit-signature')
        env = request.env(user=SUPERUSER_ID)
        config = env['qbo.config']
        environment = None
        for env_name, key in (('production', 'verifier_token'), ('sandbox', 'verifier_token_sandbox')):
            if verify_signature(body, signature, config.get(key)):
                environment = env_name
                break
        if not environment:
            _logger.warning('QuickBooks webhook refused: the signature does not match a verifier token.')
            return request.make_response('signature', status=401)
        try:
            events = parse_webhook(body)
        except ValueError:
            return request.make_response('bad body', status=400)
        Job = env['qbo.job']
        queued = 0
        for event in events:
            connections = env['qbo.connection'].search([('realm_id', '=', event['realm']),
                                                        ('environment', '=', environment),
                                                        ('state', '=', 'connected'), ('sync_active', '=', True),
                                                        ('use_webhooks', '=', True)])
            for connection in connections:
                if env['qbo.webhook.event'].search_count([('connection_id', '=', connection.id),
                                                          ('event_id', '=', event['event_id'] or '')]):
                    continue
                try:
                    with env.cr.savepoint():
                        env['qbo.webhook.event'].create({'connection_id': connection.id,
                                                         'event_id': event['event_id'] or '',
                                                         'entity': event['entity'],
                                                         'operation': event['operation']})
                except psycopg2.IntegrityError:
                    continue
                if event['operation'] in ('emailed',):
                    continue
                entity = ENTITY_NAMES.get(event['entity'], event['entity'])
                Job.enqueue(connection, 'pull', qbo_type=entity, qbo_id=event['id'], operation=event['operation'],
                            topic='webhook')
                queued += 1
        if queued:
            Job._trigger_worker()
        return request.make_response('ok', status=200)
