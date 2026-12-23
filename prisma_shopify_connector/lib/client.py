"""Small Shopify Admin GraphQL client.

It knows nothing about Odoo models. The store record builds it with plain values and gets
back plain dicts. Tests replace ``transport`` with a fake that answers like Shopify.
"""
import hashlib
import hmac
import json
import logging
import re
import time
from urllib.parse import urlencode

import requests

_logger = logging.getLogger(__name__)

DEFAULT_API_VERSION = '2026-10'
OP_RE = re.compile(r'\b(query|mutation)\s+(\w+)')
TOKEN_MARGIN = 300  # refresh a token five minutes before it expires
SHOP_RE = re.compile(r'^[a-z0-9][a-z0-9-]*\.myshopify\.com$')


class ShopifyError(Exception):
    """Shopify refused or could not answer. ``kind`` is used to group failures."""

    def __init__(self, message, kind='api_error', retryable=False, details=None):
        super().__init__(message)
        self.kind = kind
        self.retryable = retryable
        self.details = details or {}


class ShopifyTimeout(ShopifyError):
    """The call did not finish in time. Not counted as a failed attempt."""

    def __init__(self, message):
        super().__init__(message, kind='timeout', retryable=True)


class RequestsTransport:
    """Real HTTP transport. Returns (status, headers, text)."""

    def post(self, url, headers, body, timeout):
        try:
            resp = requests.post(url, headers=headers, data=body, timeout=timeout)
        except requests.Timeout as exc:
            raise ShopifyTimeout(f'Shopify did not answer in {timeout} seconds') from exc
        except requests.RequestException as exc:
            raise ShopifyError(f'Could not reach Shopify: {exc}', kind='network', retryable=True) from exc
        return resp.status_code, resp.headers, resp.text


def normalize_domain(domain):
    domain = (domain or '').strip().lower()
    for prefix in ('https://', 'http://'):
        if domain.startswith(prefix):
            domain = domain[len(prefix):]
    domain = domain.split('/')[0]
    if domain and '.' not in domain:
        domain += '.myshopify.com'
    return domain


class ShopifyClient:
    """GraphQL client with token handling, throttling and retries.

    :param domain: shop domain, for example my-shop.myshopify.com
    :param auth_type: 'token' (Admin API access token) or 'client_credentials'
    :param token_getter: callable returning (token, expires_at) or None, used to reuse a
        stored client credentials token
    :param token_setter: callable(token, expires_at) to store a fresh token
    """

    max_retries = 5

    def __init__(self, domain, auth_type='token', access_token=None, client_id=None,
                 client_secret=None, api_version=None, token_getter=None, token_setter=None,
                 transport=None, timeout=40, sleep=time.sleep, clock=time.time, base_url=None, on_call=None):
        self.domain = normalize_domain(domain)
        self.auth_type = auth_type
        self.access_token = access_token
        self.client_id = client_id
        self.client_secret = client_secret
        self.api_version = api_version or DEFAULT_API_VERSION
        self.token_getter = token_getter
        self.token_setter = token_setter
        self.transport = transport or RequestsTransport()
        self.timeout = timeout
        self.sleep = sleep
        self.clock = clock
        # base_url lets a test server stand in for https://<domain>
        self.base_url = (base_url or f'https://{self.domain}').rstrip('/')
        self.last_throttle = None
        self.calls = 0
        self.on_call = on_call

    # ------------------------------------------------------------------ tokens
    def _fetch_client_token(self):
        if not (self.client_id and self.client_secret):
            raise ShopifyError('Client ID and client secret are required.', kind='auth')
        url = f'{self.base_url}/admin/oauth/access_token'
        body = json.dumps({
            'client_id': self.client_id,
            'client_secret': self.client_secret,
            'grant_type': 'client_credentials',
        })
        status, _headers, text = self.transport.post(
            url, {'Content-Type': 'application/json', 'Accept': 'application/json'}, body, self.timeout)
        if status != 200:
            raise ShopifyError(
                f'Shopify refused the client credentials (HTTP {status}): {text[:300]}', kind='auth')
        data = json.loads(text or '{}')
        token = data.get('access_token')
        if not token:
            raise ShopifyError('Shopify did not return an access token.', kind='auth')
        expires_at = self.clock() + int(data.get('expires_in') or 86399)
        if self.token_setter:
            self.token_setter(token, expires_at)
        return token

    def _refresh_oauth(self):
        stored = self.token_getter() if self.token_getter else None
        refresh = stored[2] if stored and len(stored) > 2 else None
        if not refresh:
            raise ShopifyError('The connection to Shopify has ended. Connect the store again.', kind='auth')
        try:
            values = refresh_token(self.domain, self.client_id, self.client_secret, refresh,
                                   transport=self.transport, base_url=self.base_url, clock=self.clock)
        except ShopifyError as exc:
            raise ShopifyError(f'The connection to Shopify has ended. Connect the store again. ({exc})',
                               kind='auth') from exc
        if self.token_setter:
            self.token_setter(values['access_token'], values['expires_at'], values['refresh_token'],
                              values['refresh_expires_at'])
        return values['access_token']

    def _token(self, force=False):
        if self.auth_type == 'oauth':
            stored = self.token_getter() if self.token_getter else None
            token, expires = (stored[0], stored[1] or 0) if stored else (self.access_token, 0)
            if token and not force and (not expires or expires - TOKEN_MARGIN > self.clock()):
                return token
            return self._refresh_oauth()
        if self.auth_type != 'client_credentials':
            if not self.access_token:
                raise ShopifyError('The store has no Admin API access token.', kind='auth')
            return self.access_token
        if not force and self.token_getter:
            stored = self.token_getter()
            if stored and stored[0] and (stored[1] or 0) - TOKEN_MARGIN > self.clock():
                return stored[0]
        return self._fetch_client_token()

    # ------------------------------------------------------------------ calls
    def _wait_for_budget(self, needed=50):
        """Sleep if the last answer said the bucket is nearly empty."""
        info = self.last_throttle
        if not info:
            return
        available = info.get('currentlyAvailable') or 0
        rate = info.get('restoreRate') or 50
        if available < needed:
            wait = min((needed - available) / rate, 20)
            _logger.info('Shopify %s: waiting %.1fs for query budget', self.domain, wait)
            self.sleep(wait)

    def execute(self, query, variables=None, idempotency_key=None):
        """Run one GraphQL document and return ``data``. Raises ShopifyError."""
        match = OP_RE.search(query)
        operation = match.group(2) if match else 'query'
        started = time.monotonic()
        try:
            data = self._execute(query, variables, idempotency_key)
        except ShopifyError as exc:
            self._report(operation, started, error=str(exc))
            raise
        self._report(operation, started)
        return data

    def _report(self, operation, started, error=None):
        if not self.on_call:
            return
        cost = (self.last_throttle or {}).get('currentlyAvailable')
        try:
            self.on_call(operation, int((time.monotonic() - started) * 1000), cost, error)
        except Exception:  # a log must never break a sync
            _logger.debug('Shopify call log failed', exc_info=True)

    def _execute(self, query, variables=None, idempotency_key=None):
        url = f'{self.base_url}/admin/api/{self.api_version}/graphql.json'
        payload = json.dumps({'query': query, 'variables': variables or {}})
        refreshed = False
        attempt = 0
        while True:
            attempt += 1
            self._wait_for_budget()
            headers = {
                'Content-Type': 'application/json',
                'Accept': 'application/json',
                'X-Shopify-Access-Token': self._token(),
            }
            if idempotency_key:
                headers['Idempotency-Key'] = idempotency_key
            self.calls += 1
            status, resp_headers, text = self.transport.post(url, headers, payload, self.timeout)

            if status == 401 and self.auth_type in ('client_credentials', 'oauth') and not refreshed:
                refreshed = True
                self._token(force=True)
                continue
            if status in (401, 403):
                raise ShopifyError(
                    f'Shopify refused access (HTTP {status}). Check the token and the app scopes.',
                    kind='auth', details={'body': text[:500]})
            if status == 404:
                raise ShopifyError(
                    f'Shop or API version not found (HTTP 404) for {self.domain} {self.api_version}.',
                    kind='config')
            if status == 429 or status >= 500:
                if attempt >= self.max_retries:
                    raise ShopifyError(f'Shopify kept answering HTTP {status}.', kind='rate_limit'
                                       if status == 429 else 'shopify_down', retryable=True)
                retry_after = 0
                try:
                    retry_after = float((resp_headers or {}).get('Retry-After') or 0)
                except (TypeError, ValueError):
                    retry_after = 0
                self.sleep(retry_after or min(2 ** attempt, 30))
                continue
            if status != 200:
                raise ShopifyError(f'Unexpected HTTP {status} from Shopify: {text[:300]}')

            try:
                body = json.loads(text or '{}')
            except ValueError as exc:
                raise ShopifyError('Shopify sent an answer that is not JSON.') from exc
            cost = (body.get('extensions') or {}).get('cost') or {}
            if cost.get('throttleStatus'):
                self.last_throttle = cost['throttleStatus']
            errors = body.get('errors') or []
            if errors:
                codes = {((e.get('extensions') or {}).get('code') or '') for e in errors}
                messages = '; '.join(e.get('message', '') for e in errors)
                if 'THROTTLED' in codes or 'Throttled' in messages:
                    if attempt >= self.max_retries:
                        raise ShopifyError('Shopify throttled every retry.', kind='rate_limit', retryable=True)
                    needed = cost.get('requestedQueryCost') or 100
                    self.last_throttle = cost.get('throttleStatus') or {'currentlyAvailable': 0, 'restoreRate': 50}
                    self._wait_for_budget(needed)
                    if not cost.get('throttleStatus'):
                        self.sleep(min(2 ** attempt, 30))
                    continue
                if 'ACCESS_DENIED' in codes:
                    raise ShopifyError(f'Missing app scope: {messages}', kind='auth')
                raise ShopifyError(f'Shopify GraphQL error: {messages}', kind='api_error',
                                   details={'errors': errors})
            return body.get('data') or {}

    def mutate(self, query, variables, result_key, idempotency_key=None):
        """Run a mutation and raise on userErrors."""
        data = self.execute(query, variables, idempotency_key=idempotency_key)
        result = data.get(result_key) or {}
        user_errors = result.get('userErrors') or []
        if user_errors:
            text = '; '.join(
                f"{'.'.join(str(p) for p in (e.get('field') or []))}: {e.get('message')}".lstrip(': ')
                for e in user_errors)
            codes = {e.get('code') for e in user_errors}
            kind = 'stale_quantity' if 'CHANGE_FROM_QUANTITY_STALE' in codes else 'rejected'
            raise ShopifyError(f'Shopify rejected the change: {text}', kind=kind,
                               retryable=kind == 'stale_quantity', details={'userErrors': user_errors})
        return result

    def paginate(self, query, variables, path):
        """Yield nodes of a connection, following pageInfo. ``path`` is a list of keys."""
        variables = dict(variables or {})
        cursor = None
        while True:
            variables['after'] = cursor
            data = self.execute(query, variables)
            conn = data
            for key in path:
                conn = (conn or {}).get(key) or {}
            for edge in conn.get('edges') or []:
                yield edge['node']
            for node in conn.get('nodes') or []:
                yield node
            info = conn.get('pageInfo') or {}
            if not info.get('hasNextPage'):
                break
            cursor = info.get('endCursor')


def gid_to_id(gid):
    """gid://shopify/Product/123 -> '123'. Plain ids pass through."""
    if not gid:
        return ''
    return str(gid).rsplit('/', 1)[-1].split('?')[0]


def make_gid(kind, value):
    value = str(value)
    if value.startswith('gid://'):
        return value
    return f'gid://shopify/{kind}/{value}'


# ---------------------------------------------------------------------- app install (OAuth)
def valid_shop(domain):
    """True for a plain myshopify.com host name, as Shopify asks apps to check."""
    return bool(domain and SHOP_RE.match(domain))


def query_hmac(params, secret):
    """HMAC Shopify puts on install and callback requests: every parameter except hmac,
    sorted, joined as name=value with &, signed with the client secret, as hex."""
    pairs = []
    for key in sorted(params):
        if key in ('hmac', 'signature'):
            continue
        value = params[key]
        if isinstance(value, (list, tuple)):
            value = '["' + '", "'.join(str(v) for v in value) + '"]'
        pairs.append(f'{key}={value}')
    return hmac.new(secret.encode(), '&'.join(pairs).encode(), hashlib.sha256).hexdigest()


def verify_query(params, secret):
    given = (params or {}).get('hmac') or ''
    if not (secret and given):
        return False
    return hmac.compare_digest(query_hmac(params, secret), given)


def authorize_url(domain, client_id, scopes, redirect_uri, state, base_url=None):
    base = (base_url or f'https://{domain}').rstrip('/')
    query = urlencode({'client_id': client_id, 'scope': ','.join(scopes), 'redirect_uri': redirect_uri,
                       'state': state})
    return f'{base}/admin/oauth/authorize?{query}'


def _token_request(domain, fields, transport=None, timeout=40, base_url=None):
    base = (base_url or f'https://{domain}').rstrip('/')
    transport = transport or RequestsTransport()
    status, _headers, text = transport.post(
        f'{base}/admin/oauth/access_token',
        {'Content-Type': 'application/x-www-form-urlencoded', 'Accept': 'application/json'},
        urlencode(fields), timeout)
    try:
        data = json.loads(text or '{}')
    except ValueError:
        data = {}
    if status != 200 or not data.get('access_token'):
        reason = data.get('error_description') or data.get('error') or (text or '')[:200]
        raise ShopifyError(f'Shopify did not give an access token (HTTP {status}): {reason}', kind='auth')
    return data


def token_from_answer(data, clock=time.time):
    """Plain dict of what to store from a token answer."""
    now = clock()
    expires_in = int(data.get('expires_in') or 0)
    refresh_in = int(data.get('refresh_token_expires_in') or 0)
    return {
        'access_token': data['access_token'],
        'expires_at': now + expires_in if expires_in else 0,
        'refresh_token': data.get('refresh_token') or False,
        'refresh_expires_at': now + refresh_in if refresh_in else 0,
        'scope': data.get('scope') or '',
    }


def exchange_code(domain, client_id, client_secret, code, transport=None, base_url=None, clock=time.time):
    """Swap the code from the callback for an expiring offline token and its refresh token."""
    data = _token_request(domain, {'client_id': client_id, 'client_secret': client_secret, 'code': code,
                                   'expiring': '1'}, transport=transport, base_url=base_url)
    return token_from_answer(data, clock)


def refresh_token(domain, client_id, client_secret, refresh, transport=None, base_url=None, clock=time.time):
    data = _token_request(domain, {'client_id': client_id, 'client_secret': client_secret,
                                   'grant_type': 'refresh_token', 'refresh_token': refresh},
                          transport=transport, base_url=base_url)
    return token_from_answer(data, clock)
