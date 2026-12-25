"""QuickBooks Online Accounting API client.

OAuth 2.0 (authorization code) helpers, one client per company (realm), paging, change data
capture, batch, retries and error kinds, webhook signature checks. No Odoo import here, so the
file can be tested on its own with a fake transport.
"""
import base64
import hashlib
import hmac
import json
import logging
import time
import uuid
from urllib.parse import urlencode

import requests

_logger = logging.getLogger(__name__)

AUTHORIZE_URL = 'https://appcenter.intuit.com/connect/oauth2'
TOKEN_URL = 'https://oauth.platform.intuit.com/oauth2/v1/tokens/bearer'
REVOKE_URL = 'https://developer.api.intuit.com/v2/oauth2/tokens/revoke'
USERINFO_URL = 'https://accounts.platform.intuit.com/v1/openid_connect/userinfo'
API_URLS = {
    'production': 'https://quickbooks.api.intuit.com',
    'sandbox': 'https://sandbox-quickbooks.api.intuit.com',
}
SCOPE = 'com.intuit.quickbooks.accounting'
MINOR_VERSION = 75
PAGE_SIZE = 1000          # the most QuickBooks returns for one query
BATCH_SIZE = 30           # the most items Intuit advises in one batch call
USER_AGENT = 'Odoo QuickBooks connector (Prisma Consulting)'

# QuickBooks error codes that mean something precise to the connector
ERROR_CODES = {
    '6240': 'duplicate_name',
    '6140': 'duplicate_number',
    '5010': 'stale',
    '610': 'inactive',
    '620': 'link',
    '6200': 'closed_period',
    '6210': 'closed_period',
    '2500': 'invalid_ref',
    '2020': 'missing',
    '2050': 'too_long',
    '6000': 'rejected',
    '6190': 'company_status',
    '6570': 'usage_limit',
    '5030': 'plan',
    '600': 'duplicate_request',
    '3200': 'auth',
    '3100': 'auth',
    '120': 'plan',
    '003001': 'rate_limit',
}


class QboError(Exception):
    """kind: auth, not_found, stale, duplicate_name, duplicate_number, inactive, closed_period, invalid_ref,
    missing, rejected, plan, usage_limit, company_status, rate_limit, server, timeout, network, config."""

    def __init__(self, message, kind='rejected', status=None, code=None, detail=None, element=None, tid=None,
                 retryable=False):
        super().__init__(message)
        self.kind = kind
        self.status = status
        self.code = code
        self.detail = detail
        self.element = element
        self.tid = tid
        self.retryable = retryable


class RequestsTransport:
    """Sends the HTTP call. Tests put a fake in its place with the same method."""

    def request(self, method, url, headers, params, body, timeout):
        resp = requests.request(method, url, headers=headers, params=params, data=body, timeout=timeout)
        return resp.status_code, dict(resp.headers), resp.content


def _text(content):
    if isinstance(content, bytes):
        return content.decode('utf-8', 'replace')
    return content or ''


def _basic(client_id, client_secret):
    raw = f'{client_id}:{client_secret}'.encode()
    return 'Basic ' + base64.b64encode(raw).decode()


# ---------------------------------------------------------------------- OAuth
def authorize_url(client_id, redirect_uri, state, scope=SCOPE, base=AUTHORIZE_URL):
    """The Intuit page where the user signs in, picks the company and approves the app."""
    query = urlencode({'client_id': client_id, 'response_type': 'code', 'scope': scope,
                       'redirect_uri': redirect_uri, 'state': state})
    return f'{base}?{query}'


def _token_call(body, client_id, client_secret, transport, token_url, timeout):
    headers = {'Authorization': _basic(client_id, client_secret), 'Accept': 'application/json',
               'Content-Type': 'application/x-www-form-urlencoded', 'User-Agent': USER_AGENT}
    try:
        status, _headers, content = transport.request('POST', token_url or TOKEN_URL, headers, None,
                                                      urlencode(body), timeout)
    except requests.Timeout as exc:
        raise QboError('Intuit did not answer in time.', 'timeout', retryable=True) from exc
    except requests.RequestException as exc:
        raise QboError(f'Intuit could not be reached: {exc}', 'network', retryable=True) from exc
    text = _text(content)
    try:
        data = json.loads(text) if text else {}
    except ValueError:
        data = {}
    if status >= 500:
        raise QboError(f'Intuit sign in service error {status}.', 'server', status=status, retryable=True)
    if status != 200 or 'access_token' not in data:
        error = data.get('error') or f'HTTP {status}'
        if error == 'invalid_grant':
            raise QboError('The QuickBooks connection expired or was revoked. Connect again.', 'auth', status=status)
        if error == 'invalid_client':
            raise QboError('Intuit refused the client ID or secret. Check them in Settings.', 'config', status=status)
        raise QboError(f'Intuit refused the sign in: {error} {data.get("error_description") or ""}'.strip(),
                       'auth', status=status)
    data['received_at'] = time.time()
    return data


def exchange_code(code, redirect_uri, client_id, client_secret, transport=None, token_url=None, timeout=30):
    """Trade the code from the callback for the first access and refresh tokens."""
    return _token_call({'grant_type': 'authorization_code', 'code': code, 'redirect_uri': redirect_uri},
                       client_id, client_secret, transport or RequestsTransport(), token_url, timeout)


def refresh_tokens(refresh_token, client_id, client_secret, transport=None, token_url=None, timeout=30):
    """New access token. Intuit may hand back a new refresh token: always keep the latest one."""
    return _token_call({'grant_type': 'refresh_token', 'refresh_token': refresh_token},
                       client_id, client_secret, transport or RequestsTransport(), token_url, timeout)


def revoke_token(token, client_id, client_secret, transport=None, revoke_url=None, timeout=30):
    """Ends the connection on Intuit's side. Returns True when Intuit accepted it."""
    transport = transport or RequestsTransport()
    headers = {'Authorization': _basic(client_id, client_secret), 'Accept': 'application/json',
               'Content-Type': 'application/json', 'User-Agent': USER_AGENT}
    try:
        status, _headers, _content = transport.request('POST', revoke_url or REVOKE_URL, headers, None,
                                                       json.dumps({'token': token}), timeout)
    except requests.RequestException:
        return False
    return status == 200


def verify_signature(body, signature, verifier_token):
    """Intuit signs the raw webhook body: base64 of HMAC-SHA256 keyed with the app's verifier token."""
    if not (signature and verifier_token):
        return False
    raw = body if isinstance(body, bytes) else (body or '').encode()
    digest = hmac.new(verifier_token.strip().encode(), raw, hashlib.sha256).digest()
    expected = base64.b64encode(digest).decode()
    return hmac.compare_digest(expected, signature.strip())


def parse_webhook(body):
    """Both payload formats Intuit sends, as a flat list of
    {'realm', 'entity', 'id', 'operation', 'time', 'event_id'}."""
    data = json.loads(_text(body) or 'null')
    events = []
    if isinstance(data, list):
        # CloudEvents: one element per change, type like qbo.invoice.created.v1
        for item in data:
            parts = (item.get('type') or '').split('.')
            if len(parts) < 3:
                continue
            events.append({'realm': str(item.get('intuitaccountid') or ''), 'entity': parts[1],
                           'id': str(item.get('intuitentityid') or ''), 'operation': parts[2],
                           'time': item.get('time'), 'event_id': item.get('id')})
    elif isinstance(data, dict):
        for note in data.get('eventNotifications') or []:
            realm = str(note.get('realmId') or '')
            for ent in (note.get('dataChangeEvent') or {}).get('entities') or []:
                op = (ent.get('operation') or '').lower()
                op = {'create': 'created', 'update': 'updated', 'delete': 'deleted', 'merge': 'merged',
                      'void': 'void', 'emailed': 'emailed'}.get(op, op)
                key = '|'.join([realm, ent.get('name') or '', str(ent.get('id')), op, ent.get('lastUpdated') or ''])
                events.append({'realm': realm, 'entity': (ent.get('name') or '').lower(), 'id': str(ent.get('id')),
                               'operation': op, 'time': ent.get('lastUpdated'),
                               'event_id': hashlib.sha1(key.encode()).hexdigest()})
    return events


def ref(value, name=None):
    """{'value': id} as QuickBooks wants references."""
    if not value:
        return None
    out = {'value': str(value)}
    if name:
        out['name'] = name
    return out


def quote(text):
    """Text inside a QuickBooks query: apostrophes are escaped with a backslash."""
    return (text or '').replace('\\', '\\\\').replace("'", "\\'")


class QboClient:
    """One QuickBooks company. token_provider(force=False) returns a valid access token; the Odoo side
    refreshes and stores it. on_call(method, path, status, ms, error, read) is told about every call."""

    def __init__(self, realm_id, token_provider, environment='production', base_url=None,
                 minor_version=MINOR_VERSION, transport=None, timeout=30, retries=3, sleep=time.sleep, on_call=None,
                 page_size=PAGE_SIZE, capture=False):
        if not realm_id:
            raise QboError('The QuickBooks company is not connected yet.', 'auth')
        self.realm_id = str(realm_id)
        self.token_provider = token_provider
        self.base_url = (base_url or API_URLS.get(environment) or API_URLS['production']).rstrip('/')
        self.minor_version = minor_version or MINOR_VERSION
        self.transport = transport or RequestsTransport()
        self.timeout = timeout
        self.retries = max(1, retries)
        self.sleep = sleep
        self.on_call = on_call
        self.page_size = max(1, min(page_size or PAGE_SIZE, PAGE_SIZE))
        self.capture = capture

    # ------------------------------------------------------------------ plumbing
    def _url(self, path):
        return f'{self.base_url}/v3/company/{self.realm_id}/{path.lstrip("/")}'

    def _raise_for(self, status, headers, text, path):
        tid = (headers or {}).get('intuit_tid') or (headers or {}).get('Intuit_tid')
        try:
            data = json.loads(text) if text else {}
        except ValueError:
            data = {}
        fault = data.get('Fault') or data.get('fault') or {}
        errors = fault.get('Error') or fault.get('error') or []
        first = errors[0] if errors else {}
        code = str(first.get('code') or '')
        message = first.get('Message') or first.get('message') or ''
        detail = first.get('Detail') or first.get('detail') or ''
        element = first.get('element') or ''
        kind = ERROR_CODES.get(code)
        if status == 401:
            kind = 'auth'
        elif status == 403:
            kind = kind or 'plan'
        elif status == 404 and not kind:
            kind = 'not_found'
        elif status == 429:
            kind = 'rate_limit'
        elif status >= 500 and not kind:
            kind = 'server'
        kind = kind or 'rejected'
        if code == '610' and 'deleted' in (detail or message).lower():
            kind = 'not_found'
        text_out = ' '.join(p for p in [message, detail] if p).strip() or f'HTTP {status} on {path}'
        if element:
            text_out += f' (field {element})'
        raise QboError(text_out, kind, status=status, code=code or None, detail=detail, element=element, tid=tid,
                       retryable=kind in ('rate_limit', 'server'))

    def request(self, method, path, params=None, body=None, content_type='application/json', accept='application/json',
                raw=False, read=None):
        """One call with retries for throttling, server errors and an expired access token."""
        params = dict(params or {})
        params.setdefault('minorversion', self.minor_version)
        if isinstance(body, (dict, list)):
            body = json.dumps(body)
        read = method == 'GET' if read is None else read
        attempt = 0
        forced = False
        while True:
            attempt += 1
            headers = {'Authorization': f'Bearer {self.token_provider(force=forced)}', 'Accept': accept,
                       'User-Agent': USER_AGENT}
            if body is not None:
                headers['Content-Type'] = content_type
            started = time.monotonic()
            error = None
            status = 0
            try:
                status, resp_headers, content = self.transport.request(method, self._url(path), headers, params,
                                                                       body, self.timeout)
            except requests.Timeout as exc:
                error = QboError('QuickBooks did not answer in time.', 'timeout', retryable=True)
                error.__cause__ = exc
            except requests.RequestException as exc:
                error = QboError(f'QuickBooks could not be reached: {exc}', 'network', retryable=True)
                error.__cause__ = exc
            if error is None and status < 400:
                self._notify(method, path, status, started, None, read, body, content)
                return content if raw else self._json(content)
            if error is None:
                try:
                    self._raise_for(status, resp_headers, _text(content), path)
                except QboError as exc:
                    error = exc
            self._notify(method, path, status, started, str(error), read, body,
                         content if error.kind not in ('timeout', 'network') else None)
            if error.kind == 'auth' and not forced and status == 401:
                forced = True
                continue
            if error.retryable and attempt < self.retries:
                wait = 2 ** attempt
                if error.kind == 'rate_limit':
                    try:
                        wait = max(wait, int((resp_headers or {}).get('Retry-After') or 0))
                    except (TypeError, ValueError, UnboundLocalError):
                        pass
                self.sleep(min(wait, 30))
                continue
            raise error

    @staticmethod
    def _json(content):
        text = _text(content)
        if not text:
            return {}
        try:
            return json.loads(text)
        except ValueError as exc:
            raise QboError('QuickBooks answered with something that is not JSON.', 'server', retryable=True) from exc

    def _notify(self, method, path, status, started, error, read, sent=None, answer=None):
        if self.on_call:
            extra = {}
            if self.capture:
                extra = {'sent': _text(sent)[:20000] if not isinstance(sent, bytes) or len(sent) < 20000 else
                         '(file)', 'answer': _text(answer)[:20000] if answer is not None else ''}
            try:
                self.on_call(method, path, status, int((time.monotonic() - started) * 1000), error, read, **extra)
            except Exception:  # logging must never break a sync
                _logger.debug('QuickBooks call log failed', exc_info=True)

    # ------------------------------------------------------------------ reading
    def query(self, statement, entity=None):
        """All rows of a SELECT, page by page. entity is the key in QueryResponse (the FROM name)."""
        if entity is None:
            words = statement.split()
            upper = [w.upper() for w in words]
            entity = words[upper.index('FROM') + 1] if 'FROM' in upper else None
        start = 1
        while True:
            page = f'{statement} STARTPOSITION {start} MAXRESULTS {self.page_size}'
            data = self.request('GET', 'query', params={'query': page})
            rows = (data.get('QueryResponse') or {}).get(entity) or []
            yield from rows
            if len(rows) < self.page_size:
                return
            start += len(rows)

    def find(self, entity, where=None, order=None):
        statement = f'SELECT * FROM {entity}'
        if where:
            statement += f' WHERE {where}'
        if order:
            statement += f' ORDERBY {order}'
        return list(self.query(statement, entity))

    def count(self, entity, where=None):
        statement = f'SELECT COUNT(*) FROM {entity}' + (f' WHERE {where}' if where else '')
        data = self.request('GET', 'query', params={'query': statement})
        return int((data.get('QueryResponse') or {}).get('totalCount') or 0)

    def read(self, entity, qbo_id, params=None):
        data = self.request('GET', f'{entity.lower()}/{qbo_id}', params=params)
        return data.get(entity) or {}

    def company_info(self):
        data = self.request('GET', f'companyinfo/{self.realm_id}')
        return data.get('CompanyInfo') or {}

    def preferences(self):
        return self.request('GET', 'preferences').get('Preferences') or {}

    def cdc(self, entities, since):
        """Changed records per entity since a moment (QuickBooks looks back 30 days at most).
        Deleted ones come with status Deleted."""
        data = self.request('GET', 'cdc', params={'entities': ','.join(entities), 'changedSince': since})
        out = {}
        for block in data.get('CDCResponse') or []:
            for response in block.get('QueryResponse') or []:
                for key, value in response.items():
                    if isinstance(value, list):
                        out.setdefault(key, []).extend(value)
        return out

    def report(self, name, **params):
        return self.request('GET', f'reports/{name}', params={k: v for k, v in params.items() if v not in (None, '')})

    def pdf(self, entity, qbo_id):
        return self.request('GET', f'{entity.lower()}/{qbo_id}/pdf', accept='application/pdf', raw=True)

    # ------------------------------------------------------------------ writing
    def create(self, entity, payload, request_id=None):
        params = {'requestid': request_id[:50]} if request_id else None
        data = self.request('POST', entity.lower(), params=params, body=payload)
        return data.get(entity) or {}

    def update(self, entity, payload, sparse=True, request_id=None):
        body = dict(payload)
        if sparse:
            body['sparse'] = True
        params = {'requestid': request_id[:50]} if request_id else None
        data = self.request('POST', entity.lower(), params=params, body=body)
        return data.get(entity) or {}

    def delete(self, entity, qbo_id, sync_token):
        data = self.request('POST', entity.lower(), params={'operation': 'delete'},
                            body={'Id': str(qbo_id), 'SyncToken': str(sync_token or 0)})
        return data.get(entity) or {}

    def void(self, entity, qbo_id, sync_token):
        params = {'operation': 'void'}
        body = {'Id': str(qbo_id), 'SyncToken': str(sync_token or 0)}
        if entity in ('Payment', 'SalesReceipt', 'BillPayment'):
            params = {'operation': 'update', 'include': 'void'}
            body['sparse'] = True
        data = self.request('POST', entity.lower(), params=params, body=body)
        return data.get(entity) or {}

    def send(self, entity, qbo_id, email=None):
        params = {'sendTo': email} if email else None
        return self.request('POST', f'{entity.lower()}/{qbo_id}/send', params=params, body='',
                            content_type='application/octet-stream').get(entity) or {}

    def batch(self, items):
        """items: [(operation, entity, payload)]; returns [(entity data or None, QboError or None)] in order."""
        results = []
        for start in range(0, len(items), BATCH_SIZE):
            chunk = items[start:start + BATCH_SIZE]
            body = {'BatchItemRequest': [{'bId': str(i), 'operation': op, entity: payload}
                                         for i, (op, entity, payload) in enumerate(chunk)]}
            data = self.request('POST', 'batch', body=body, read=False)
            answers = {a.get('bId'): a for a in data.get('BatchItemResponse') or []}
            for i, (_op, entity, _payload) in enumerate(chunk):
                answer = answers.get(str(i)) or {}
                if answer.get('Fault'):
                    try:
                        self._raise_for(400, {}, json.dumps({'Fault': answer['Fault']}), 'batch')
                    except QboError as exc:
                        results.append((None, exc))
                else:
                    results.append((answer.get(entity), None))
        return results

    def upload(self, filename, mimetype, content, entity=None, entity_id=None, note=None):
        """Attach a file, linked to a transaction when entity and entity_id are given."""
        boundary = uuid.uuid4().hex
        meta = {'FileName': filename, 'ContentType': mimetype}
        if entity and entity_id:
            meta['AttachableRef'] = [{'EntityRef': {'type': entity, 'value': str(entity_id)}}]
        if note:
            meta['Note'] = note[:2000]
        parts = [
            f'--{boundary}\r\nContent-Disposition: form-data; name="file_metadata_01"; filename="attachment.json"\r\n'
            f'Content-Type: application/json\r\n\r\n{json.dumps(meta)}\r\n'.encode(),
            f'--{boundary}\r\nContent-Disposition: form-data; name="file_content_01"; filename="{filename}"\r\n'
            f'Content-Type: {mimetype}\r\n\r\n'.encode() + content + b'\r\n',
            f'--{boundary}--\r\n'.encode(),
        ]
        data = self.request('POST', 'upload', body=b''.join(parts),
                            content_type=f'multipart/form-data; boundary={boundary}', read=False)
        answers = data.get('AttachableResponse') or []
        return (answers[0].get('Attachable') if answers else None) or {}


def new_request_id(*parts):
    """Same parts give the same id, so a resent create is not made twice by QuickBooks."""
    key = '|'.join(str(p) for p in parts)
    return hashlib.sha1(key.encode()).hexdigest()[:40]
