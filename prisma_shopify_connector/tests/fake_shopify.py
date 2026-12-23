"""A small stand-in for the Shopify Admin API, used by the tests and the end to end run.

It answers the GraphQL documents of ``lib/queries.py`` by operation name, keeps products,
orders, stock and fulfilment orders in memory, and records every call so tests can check
what was sent. It can also be told to throttle, fail or time out.
"""
import copy
import json
import re
from urllib.parse import parse_qsl

try:
    from odoo.addons.prisma_shopify_connector.lib.client import ShopifyTimeout
except ImportError:  # used outside Odoo by the end to end fake server
    class ShopifyTimeout(Exception):
        pass

OP_RE = re.compile(r'\b(query|mutation)\s+(\w+)')


PRESENTMENT_RATE = 1.0
PRESENTMENT_CURRENCY = 'USD'


def money(amount, currency='USD'):
    return {'shopMoney': {'amount': f'{amount:.2f}', 'currencyCode': currency},
            'presentmentMoney': {'amount': f'{amount * PRESENTMENT_RATE:.2f}', 'currencyCode': PRESENTMENT_CURRENCY}}


def address(first='Ada', last='Lovelace', street='1 Main St', city='Springfield', zip_code='12345',
            country='US', province='IL', company=None):
    return {'firstName': first, 'lastName': last, 'name': f'{first} {last}'.strip(), 'company': company,
            'phone': None, 'address1': street, 'address2': None, 'city': city, 'zip': zip_code,
            'province': province, 'provinceCode': province, 'country': country, 'countryCodeV2': country}


def variant(vid, sku, price, options=None, cost=None, barcode=None, requires_shipping=True, tracked=True,
            weight=None, metafields=None):
    return {
        'id': f'gid://shopify/ProductVariant/{vid}', 'title': ' / '.join(v for _n, v in (options or [])) or 'Default Title',
        'sku': sku, 'barcode': barcode, 'price': f'{price:.2f}', 'compareAtPrice': None, 'position': 1,
        'taxable': True,
        'selectedOptions': [{'name': n, 'value': v} for n, v in (options or [('Title', 'Default Title')])],
        'inventoryItem': {
            'id': f'gid://shopify/InventoryItem/{vid}', 'tracked': tracked, 'requiresShipping': requires_shipping,
            'unitCost': {'amount': f'{cost:.2f}'} if cost is not None else None,
            'measurement': {'weight': {'value': weight, 'unit': 'GRAMS'}} if weight is not None else {'weight': None},
        },
        'metafields': {'nodes': [{'namespace': k.split('.')[0], 'key': k.split('.')[1], 'value': v, 'type': 'single_line_text_field'}
                                 for k, v in (metafields or {}).items()]},
    }


def product(pid, title, variants, options=None, status='ACTIVE', metafields=None, updated='2026-12-20T10:00:00Z'):
    opts = []
    for pos, (name, values) in enumerate(options or [('Title', ['Default Title'])], start=1):
        opts.append({'name': name, 'position': pos, 'optionValues': [{'name': v} for v in values]})
    return {
        'id': f'gid://shopify/Product/{pid}', 'title': title, 'handle': title.lower().replace(' ', '-'),
        'status': status, 'vendor': 'Prisma Test', 'productType': 'Hats', 'tags': ['test'],
        'descriptionHtml': f'<p>{title} description</p>', 'updatedAt': updated, 'options': opts,
        'featuredMedia': None,
        'metafields': {'nodes': [{'namespace': k.split('.')[0], 'key': k.split('.')[1], 'value': v, 'type': 'single_line_text_field'}
                                 for k, v in (metafields or {}).items()]},
        'variants': {'pageInfo': {'hasNextPage': False, 'endCursor': None}, 'nodes': variants},
    }


def line_item(lid, variant_gid, sku, qty, price, tax_rate=0.0, tax_title='Sales tax', discount=0.0,
              properties=None, requires_shipping=True, gift_card=False, current_qty=None, included=False):
    total = price * qty - discount
    if included:
        tax = round(total - total / (1 + tax_rate), 2) if tax_rate else 0.0
    else:
        tax = round(total * tax_rate, 2)
    return {
        'id': f'gid://shopify/LineItem/{lid}', 'name': sku or 'Custom item', 'title': sku or 'Custom item',
        'sku': sku, 'quantity': qty, 'currentQuantity': qty if current_qty is None else current_qty,
        'requiresShipping': requires_shipping, 'isGiftCard': gift_card,
        'variant': {'id': variant_gid} if variant_gid else None,
        'product': None,
        'originalUnitPriceSet': money(price),
        'discountAllocations': [{'allocatedAmountSet': money(discount)}] if discount else [],
        'taxLines': [{'title': tax_title, 'rate': tax_rate, 'priceSet': money(tax)}] if tax_rate else [],
        'customAttributes': [{'key': k, 'value': v} for k, v in (properties or {}).items()],
    }


def order(oid, name, lines, shipping=0.0, shipping_tax_rate=0.0, included=False, status='PAID',
          fulfillment='UNFULFILLED', customer=True, email='ada@example.com', gateway='shopify_payments',
          shipping_discount=0.0, tip=0.0, refunds=None, cancelled=False, test=False,
          customer_first='Ada', customer_last='Lovelace', updated='2026-12-21T09:00:00Z',
          created='2026-12-21T08:00:00Z', total_override=None):
    subtotal = sum(float(li['originalUnitPriceSet']['shopMoney']['amount']) * li['quantity']
                   - sum(float(d['allocatedAmountSet']['shopMoney']['amount']) for d in li['discountAllocations'])
                   for li in lines)
    tax = sum(float(t['priceSet']['shopMoney']['amount']) for li in lines for t in li['taxLines'])
    ship_net = shipping - shipping_discount
    ship_tax = 0.0
    if shipping_tax_rate:
        ship_tax = round(ship_net - ship_net / (1 + shipping_tax_rate), 2) if included else round(ship_net * shipping_tax_rate, 2)
    tax += ship_tax
    total = subtotal + ship_net + tip + (0 if included else tax)
    refunded = sum(float(r['totalRefundedSet']['shopMoney']['amount']) for r in refunds or [])
    cust = None
    if customer:
        cust = {'id': f'gid://shopify/Customer/{oid}', 'firstName': customer_first, 'lastName': customer_last,
                'note': None, 'tags': [],
                'defaultEmailAddress': {'emailAddress': email} if email else None, 'defaultPhoneNumber': None,
                'defaultAddress': address(customer_first or 'Ada', customer_last or 'Lovelace')}
    shipping_lines = []
    if shipping:
        shipping_lines.append({
            'title': 'Standard', 'code': 'STD', 'originalPriceSet': money(shipping),
            'discountedPriceSet': money(ship_net),
            'taxLines': [{'title': 'Sales tax', 'rate': shipping_tax_rate, 'priceSet': money(ship_tax)}] if shipping_tax_rate else [],
        })
    return {
        'id': f'gid://shopify/Order/{oid}', 'legacyResourceId': str(oid), 'name': name, 'email': email,
        'phone': None, 'createdAt': created, 'updatedAt': updated, 'processedAt': created,
        'cancelledAt': '2026-12-21T10:00:00Z' if cancelled else None, 'cancelReason': None,
        'closed': False, 'test': test, 'displayFinancialStatus': status,
        'displayFulfillmentStatus': fulfillment, 'taxesIncluded': included, 'currencyCode': 'USD',
        'note': 'Leave at the door', 'tags': [], 'paymentGatewayNames': [gateway] if gateway else [],
        'sourceName': 'web', 'customAttributes': [], 'presentmentCurrencyCode': PRESENTMENT_CURRENCY,
        'risk': {'recommendation': 'ACCEPT', 'assessments': [{'riskLevel': 'LOW'}]},
        'customer': cust,
        'billingAddress': address(customer_first or 'Bill', customer_last or 'Payer') if customer or True else None,
        'shippingAddress': address('Grace', 'Hopper', '9 Ship Rd', 'Arlington', '22201', 'US', 'VA'),
        'totalPriceSet': money(total_override if total_override is not None else total),
        'subtotalPriceSet': money(subtotal), 'totalTaxSet': money(tax),
        'totalDiscountsSet': money(sum(float(d['allocatedAmountSet']['shopMoney']['amount']) for li in lines for d in li['discountAllocations'])),
        'totalShippingPriceSet': money(ship_net), 'totalTipReceivedSet': money(tip),
        'totalRefundedSet': money(refunded),
        'lineItems': {'nodes': lines},
        'shippingLines': {'nodes': shipping_lines},
        'refunds': refunds or [],
    }


class FakeShopify:
    """In-memory Shopify. ``post`` has the signature of the client transport."""

    def __init__(self):
        self.shop = {'name': 'Prisma Test Shop', 'email': 'shop@example.com', 'currencyCode': 'USD',
                     'ianaTimezone': 'America/New_York', 'myshopifyDomain': 'prisma-test.myshopify.com'}
        self.locations = [
            {'id': 'gid://shopify/Location/1', 'name': 'Main warehouse', 'isActive': True,
             'fulfillsOnlineOrders': True, 'address': {'city': 'Springfield', 'countryCode': 'US'}},
        ]
        self.products = {}
        self.orders = {}
        self.inventory = {}          # (item gid, location gid) -> available
        self.fulfillment_orders = {}  # order gid -> list of FO dicts
        self.webhooks = []
        self.calls = []              # (operation, variables, headers)
        self.token_requests = 0
        self.tokens_issued = []
        self.valid_tokens = {'shpat_test'}
        self.throttle_next = 0
        self.fail_next = []          # list of HTTP status codes to answer next
        self.timeout_next = 0
        self.stale_next = 0
        self.page_size = 2
        self.fulfillments = []
        self.scopes = ['write_products', 'write_inventory', 'read_locations', 'read_orders', 'read_all_orders',
                       'write_customers', 'read_shopify_payments_payouts',
                       'write_merchant_managed_fulfillment_orders', 'write_assigned_fulfillment_orders',
                       'write_orders']
        self.customers = {}
        self.customer_inputs = []
        self.payouts = []
        self.balance_transactions = {}   # payout number -> list of transactions
        # app install (OAuth)
        self.app_client_id = 'app_client'
        self.app_secret = 'app_secret'
        self.codes = {}                  # code -> shop
        self.refresh_tokens = {}         # refresh token -> shop
        self.oauth_requests = []
        self.access_lifetime = 3600
        self.uninstalled = False
        self.cancelled = []

    # ------------------------------------------------------------------ helpers
    def add_product(self, node):
        self.products[node['id']] = node
        for v in node['variants']['nodes']:
            self.inventory.setdefault((v['inventoryItem']['id'], self.locations[0]['id']), 0)
        return node

    def add_order(self, node):
        self.orders[node['id']] = node
        fo_lines = [{'id': f"gid://shopify/FulfillmentOrderLineItem/{li['id'].rsplit('/', 1)[-1]}",
                     'remainingQuantity': li['currentQuantity'], 'lineItem': {'id': li['id']}}
                    for li in node['lineItems']['nodes'] if li['requiresShipping']]
        self.fulfillment_orders[node['id']] = [{
            'id': f"gid://shopify/FulfillmentOrder/{node['id'].rsplit('/', 1)[-1]}", 'status': 'OPEN',
            'assignedLocation': {'location': {'id': self.locations[0]['id']}},
            'lineItems': {'nodes': fo_lines},
        }]
        return node

    def ops(self, name):
        return [c for c in self.calls if c[0] == name]

    def _cost(self, available=1900.0):
        return {'requestedQueryCost': 10, 'actualQueryCost': 10,
                'throttleStatus': {'maximumAvailable': 2000.0, 'currentlyAvailable': available, 'restoreRate': 100.0}}

    def _ok(self, data, available=1900.0):
        return 200, {}, json.dumps({'data': data, 'extensions': {'cost': self._cost(available)}})

    def _page(self, items, after):
        start = int(after) if after else 0
        chunk = items[start:start + self.page_size]
        has_next = start + self.page_size < len(items)
        return {'pageInfo': {'hasNextPage': has_next, 'endCursor': str(start + self.page_size) if has_next else None},
                'nodes': copy.deepcopy(chunk)}

    # ------------------------------------------------------------------ transport
    def post(self, url, headers, body, timeout):
        if self.timeout_next:
            self.timeout_next -= 1
            raise ShopifyTimeout('fake timeout')
        if url.endswith('/admin/oauth/access_token'):
            try:
                data = json.loads(body)
            except ValueError:
                data = dict(parse_qsl(body))
            if data.get('code') or data.get('grant_type') == 'refresh_token':
                return self._oauth_token(data)
            self.token_requests += 1
            if data.get('client_secret') != 'secret_ok':
                return 400, {}, json.dumps({'error': 'invalid_client'})
            token = f'cc_token_{self.token_requests}'
            self.valid_tokens.add(token)
            self.tokens_issued.append(token)
            return 200, {}, json.dumps({'access_token': token, 'scope': 'read_orders', 'expires_in': 86399})
        if self.fail_next:
            status = self.fail_next.pop(0)
            return status, {'Retry-After': '1'}, 'error'
        if headers.get('X-Shopify-Access-Token') not in self.valid_tokens:
            return 401, {}, json.dumps({'errors': '[API] Invalid API key or access token'})
        payload = json.loads(body)
        query, variables = payload['query'], payload.get('variables') or {}
        match = OP_RE.search(query)
        op = match.group(2) if match else 'anonymous'
        self.calls.append((op, copy.deepcopy(variables), dict(headers)))
        if self.throttle_next:
            self.throttle_next -= 1
            return 200, {}, json.dumps({'errors': [{'message': 'Throttled', 'extensions': {'code': 'THROTTLED'}}],
                                        'extensions': {'cost': {'requestedQueryCost': 50, 'actualQueryCost': None,
                                                                'throttleStatus': {'maximumAvailable': 2000.0,
                                                                                   'currentlyAvailable': 10,
                                                                                   'restoreRate': 100.0}}}})
        handler = getattr(self, f'op_{op}', None)
        if not handler:
            return 200, {}, json.dumps({'errors': [{'message': f'Unknown operation {op}'}]})
        return handler(variables, query)

    # ------------------------------------------------------------------ operations
    def op_ShopInfo(self, v, q):
        return self._ok({'shop': self.shop})

    def op_Locations(self, v, q):
        return self._ok({'locations': self._page(self.locations, v.get('after'))})

    def _filter_updated(self, items, query):
        m = re.search(r"updated_at:>='([^']+)'", query or '')
        if not m:
            return items
        since = m.group(1)
        return [i for i in items if (i.get('updatedAt') or '') >= since]

    def op_Products(self, v, q):
        items = self._filter_updated(list(self.products.values()), v.get('query'))
        return self._ok({'products': self._page(items, v.get('after'))})

    def op_Product(self, v, q):
        return self._ok({'product': copy.deepcopy(self.products.get(v['id']))})

    def op_ProductVariantsPage(self, v, q):
        node = self.products.get(v['id'])
        return self._ok({'product': {'variants': {'pageInfo': {'hasNextPage': False, 'endCursor': None},
                                                  'nodes': copy.deepcopy(node.get('extra_variants', []))}}})

    def op_Orders(self, v, q):
        items = self._filter_updated(list(self.orders.values()), v.get('query'))
        return self._ok({'orders': self._page(items, v.get('after'))})

    def op_Order(self, v, q):
        return self._ok({'order': copy.deepcopy(self.orders.get(v['id']))})

    def op_InventoryLevels(self, v, q):
        nodes = []
        for item in v['ids']:
            key = (item, v['locationId'])
            if key in self.inventory:
                qty = self.inventory[key]
                nodes.append({'id': item, 'inventoryLevel': {'quantities': [
                    {'name': 'available', 'quantity': qty}, {'name': 'on_hand', 'quantity': qty}]}})
            else:
                nodes.append({'id': item, 'inventoryLevel': None})
        return self._ok({'nodes': nodes})

    def op_InventorySet(self, v, q):
        assert '@idempotent' in q, 'inventorySetQuantities must carry the idempotent directive'
        assert v.get('key'), 'idempotency key missing'
        if self.stale_next:
            self.stale_next -= 1
            return self._ok({'inventorySetQuantities': {'inventoryAdjustmentGroup': None, 'userErrors': [
                {'field': ['input', 'quantities', '0', 'changeFromQuantity'], 'message': 'stale',
                 'code': 'CHANGE_FROM_QUANTITY_STALE'}]}})
        for qty in v['input']['quantities']:
            assert 'changeFromQuantity' in qty, 'changeFromQuantity is required from 2026-04'
            key = (qty['inventoryItemId'], qty['locationId'])
            if qty['changeFromQuantity'] is not None and self.inventory.get(key) != qty['changeFromQuantity']:
                return self._ok({'inventorySetQuantities': {'inventoryAdjustmentGroup': None, 'userErrors': [
                    {'field': ['input'], 'message': 'stale', 'code': 'CHANGE_FROM_QUANTITY_STALE'}]}})
            self.inventory[key] = qty['quantity']
        return self._ok({'inventorySetQuantities': {'inventoryAdjustmentGroup': {'id': 'gid://shopify/InventoryAdjustmentGroup/1'},
                                                    'userErrors': []}})

    def op_ProductSet(self, v, q):
        pid = 9000 + len(self.products)
        inp = v['input']
        variants = []
        for i, vin in enumerate(inp['variants'], start=1):
            vid = pid * 10 + i
            variants.append({'id': f'gid://shopify/ProductVariant/{vid}', 'sku': vin.get('sku'), 'barcode': vin.get('barcode'),
                             'selectedOptions': [{'name': o['optionName'], 'value': o['name']} for o in vin['optionValues']],
                             'inventoryItem': {'id': f'gid://shopify/InventoryItem/{vid}'}})
        node = {'id': f'gid://shopify/Product/{pid}', 'status': inp.get('status', 'DRAFT'),
                'variants': {'nodes': variants}}
        self.products[node['id']] = dict(node, title=inp['title'], input=inp)
        return self._ok({'productSet': {'product': node, 'userErrors': []}})

    def op_VariantsBulkUpdate(self, v, q):
        return self._ok({'productVariantsBulkUpdate': {'productVariants': [
            {'id': x['id'], 'price': x.get('price'), 'sku': None, 'barcode': x.get('barcode')} for x in v['variants']],
            'userErrors': []}})

    def op_FulfillmentOrders(self, v, q):
        return self._ok({'order': {'id': v['id'], 'fulfillmentOrders': {'nodes': copy.deepcopy(
            self.fulfillment_orders.get(v['id'], []))}}})

    def op_FulfillmentCreate(self, v, q):
        f = v['fulfillment']
        for group in f['lineItemsByFulfillmentOrder']:
            for fo in [fo for fos in self.fulfillment_orders.values() for fo in fos if fo['id'] == group['fulfillmentOrderId']]:
                for item in group['fulfillmentOrderLineItems']:
                    for line in fo['lineItems']['nodes']:
                        if line['id'] == item['id']:
                            line['remainingQuantity'] -= item['quantity']
                if all(l['remainingQuantity'] == 0 for l in fo['lineItems']['nodes']):
                    fo['status'] = 'CLOSED'
        self.fulfillments.append(f)
        fid = f'gid://shopify/Fulfillment/{len(self.fulfillments)}'
        return self._ok({'fulfillmentCreate': {'fulfillment': {'id': fid, 'status': 'SUCCESS'}, 'userErrors': []}})

    def op_Webhooks(self, v, q):
        return self._ok({'webhookSubscriptions': self._page(self.webhooks, v.get('after'))})

    def op_WebhookCreate(self, v, q):
        node = {'id': f'gid://shopify/WebhookSubscription/{len(self.webhooks) + 1}', 'topic': v['topic'],
                'uri': v['sub']['uri']}
        self.webhooks.append(node)
        return self._ok({'webhookSubscriptionCreate': {'webhookSubscription': node, 'userErrors': []}})

    def op_WebhookDelete(self, v, q):
        self.webhooks = [w for w in self.webhooks if w['id'] != v['id']]
        return self._ok({'webhookSubscriptionDelete': {'deletedWebhookSubscriptionId': v['id'], 'userErrors': []}})

    def issue_code(self, shop='prisma-test.myshopify.com'):
        code = f'code_{len(self.codes) + 1}'
        self.codes[code] = shop
        return code

    def _oauth_token(self, data):
        self.oauth_requests.append(dict(data))
        if data.get('client_id') != self.app_client_id or data.get('client_secret') != self.app_secret:
            return 401, {}, json.dumps({'error': 'invalid_client'})
        if data.get('grant_type') == 'refresh_token':
            if data.get('refresh_token') not in self.refresh_tokens or self.uninstalled:
                return 401, {}, json.dumps({'error': 'invalid_grant',
                                            'error_description': 'This request requires an active refresh_token'})
            self.refresh_tokens.pop(data['refresh_token'])
        else:
            if self.codes.pop(data.get('code'), None) is None:
                return 400, {}, json.dumps({'error': 'invalid_request', 'error_description': 'code already used'})
        n = len(self.oauth_requests)
        token, refresh = f'shpat_oauth_{n}', f'shprt_{n}'
        self.valid_tokens.add(token)
        self.refresh_tokens[refresh] = True
        answer = {'access_token': token, 'scope': ','.join(self.scopes)}
        if data.get('expiring') == '1' or data.get('grant_type') == 'refresh_token':
            answer.update(expires_in=self.access_lifetime, refresh_token=refresh, refresh_token_expires_in=7776000)
        return 200, {}, json.dumps(answer)

    def op_AppUninstall(self, v, q):
        self.uninstalled = True
        self.webhooks = []
        self.valid_tokens = set()
        return self._ok({'appUninstall': {'app': {'id': 'gid://shopify/App/1'}, 'userErrors': []}})

    def op_OrderCancel(self, v, q):
        self.cancelled.append(dict(v))
        order = self.orders.get(v['orderId'])
        if order is None:
            return self._ok({'orderCancel': {'job': None, 'orderCancelUserErrors': [
                {'field': ['orderId'], 'message': 'Order does not exist', 'code': 'NOT_FOUND'}]}})
        order['cancelledAt'] = '2026-12-22T12:00:00Z'
        return self._ok({'orderCancel': {'job': {'id': 'gid://shopify/Job/1', 'done': False},
                                         'orderCancelUserErrors': []}})

    def op_AccessScopes(self, v, q):
        return self._ok({'currentAppInstallation': {'accessScopes': [{'handle': h} for h in self.scopes]}})

    def add_customer(self, cid, first, last, email, tags=None, updated='2026-12-20T10:00:00Z', note=None):
        node = {'id': f'gid://shopify/Customer/{cid}', 'firstName': first, 'lastName': last, 'note': note,
                'tags': tags or [], 'updatedAt': updated,
                'defaultEmailAddress': {'emailAddress': email} if email else None,
                'defaultPhoneNumber': {'phoneNumber': '+15550001111'},
                'defaultAddress': address(first or 'Bo', last or 'Diddley'),
                'numberOfOrders': '2', 'amountSpent': {'amount': '120.00', 'currencyCode': 'USD'}}
        self.customers[node['id']] = node
        return node

    def op_Customers(self, v, q):
        items = self._filter_updated(list(self.customers.values()), v.get('query'))
        return self._ok({'customers': self._page(items, v.get('after'))})

    def op_Customer(self, v, q):
        return self._ok({'customer': copy.deepcopy(self.customers.get(v['id']))})

    def op_CustomerCreate(self, v, q):
        self.customer_inputs.append(('create', v['input']))
        cid = f'gid://shopify/Customer/{8000 + len(self.customer_inputs)}'
        return self._ok({'customerCreate': {'customer': {'id': cid}, 'userErrors': []}})

    def op_CustomerUpdate(self, v, q):
        self.customer_inputs.append(('update', v['input']))
        return self._ok({'customerUpdate': {'customer': {'id': v['input']['id']}, 'userErrors': []}})

    def add_payout(self, pid, date, net, fee, status='PAID', transactions=None):
        node = {'id': f'gid://shopify/ShopifyPaymentsPayout/{pid}', 'issuedAt': f'{date}T08:00:00Z', 'status': status,
                'net': {'amount': f'{net:.2f}', 'currencyCode': 'USD'},
                'summary': {'chargesFee': {'amount': f'{fee:.2f}'}, 'chargesGross': {'amount': f'{net + fee:.2f}'},
                            'refundsFee': {'amount': '0.00'}, 'refundsFeeGross': {'amount': '0.00'},
                            'adjustmentsFee': {'amount': '0.00'}, 'adjustmentsGross': {'amount': '0.00'}}}
        self.payouts.append(node)
        self.balance_transactions[str(pid)] = transactions or []
        return node

    def op_Payouts(self, v, q):
        return self._ok({'shopifyPaymentsAccount': {'payouts': self._page(self.payouts, v.get('after'))}})

    def op_BalanceTransactions(self, v, q):
        pid = (v.get('query') or '').split(':')[-1]
        return self._ok({'shopifyPaymentsAccount': {'balanceTransactions': self._page(
            self.balance_transactions.get(pid, []), v.get('after'))}})
