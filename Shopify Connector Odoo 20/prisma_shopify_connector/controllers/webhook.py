import base64
import hashlib
import hmac
import json
import logging

from odoo import http
from odoo.http import request

from ..lib import queries as Q
from ..lib.client import make_gid

_logger = logging.getLogger(__name__)


def verify_hmac(secret, body, header):
    """True when ``header`` is the base64 HMAC SHA256 of ``body`` with ``secret``."""
    if not (secret and header):
        return False
    digest = base64.b64encode(hmac.new(secret.encode(), body, hashlib.sha256).digest()).decode()
    return hmac.compare_digest(digest, header.strip())


class ShopifyWebhook(http.Controller):

    @http.route('/shopify/webhook/<string:token>', type='http', auth='none', methods=['POST'],
                csrf=False, save_session=False, readonly=False)
    def receive(self, token, **_kw):
        env = request.env(su=True)
        store = env['shopify.store'].search([('webhook_token', '=', token), ('active', '=', True)], limit=1)
        if not store:
            return request.make_response('Unknown store', status=404)
        body = request.httprequest.get_data()
        headers = request.httprequest.headers
        secrets = [s for s in (store.webhook_secret, store.client_secret) if s]
        if not secrets:
            _logger.error('Shopify %s: webhook received but no secret is set to check it', store.domain)
            return request.make_response('Not configured', status=500)
        signature = headers.get('X-Shopify-Hmac-Sha256')
        if not any(verify_hmac(s, body, signature) for s in secrets):
            _logger.warning('Shopify %s: webhook with a bad signature refused', store.domain)
            return request.make_response('Bad signature', status=401)

        topic = (headers.get('X-Shopify-Topic') or '').replace('/', '_').upper()
        webhook_id = headers.get('X-Shopify-Webhook-Id')
        kind = Q.WEBHOOK_TOPICS.get(topic)
        if not kind:
            return request.make_response('Ignored', status=200)
        Seen = env['shopify.webhook.delivery']
        if webhook_id and Seen.search_count([('store_id', '=', store.id), ('webhook_id', '=', webhook_id)]):
            return request.make_response('Duplicate', status=200)
        try:
            data = json.loads(body or b'{}')
        except ValueError:
            return request.make_response('Bad JSON', status=400)
        gid = data.get('admin_graphql_api_id') or make_gid(
            {'order': 'Order', 'product': 'Product', 'customer': 'Customer'}[kind], data.get('id'))
        if webhook_id:
            Seen.create({'store_id': store.id, 'webhook_id': webhook_id, 'topic': topic})
        # the REST shaped webhook body is not kept: the job reads the record through GraphQL
        reference = data.get('name') or data.get('title') or ' '.join(
            filter(None, [data.get('first_name'), data.get('last_name')])) or None
        env['shopify.job'].enqueue(store, kind, gid, payload='', reference=reference, topic=topic, priority=3)
        env['shopify.job']._trigger_worker()
        return request.make_response('OK', status=200)
