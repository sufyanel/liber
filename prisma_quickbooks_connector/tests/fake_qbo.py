"""A small QuickBooks Online that answers like Intuit does, for the tests: OAuth, queries, change data
capture, sync tokens, unique names, used document numbers, balances moved by payments, batch, reports."""
import base64
import copy
import hashlib
import hmac
import itertools
import json
import re
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlparse

CLIENT_ID = 'test-client-id'
CLIENT_SECRET = 'test-client-secret'
VERIFIER = 'test-verifier-token'
REALM = '9341455555555555'

NAME_LISTS = ('Customer', 'Vendor', 'Employee')
SALES_DOCS = ('Invoice', 'CreditMemo', 'SalesReceipt', 'RefundReceipt', 'Estimate')
PURCHASE_DOCS = ('Bill', 'VendorCredit', 'PurchaseOrder', 'Purchase')


_LAST = ['']


def now_text():
    """Like LastUpdatedTime, but never twice the same, so a change is always seen as one."""
    text = datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.%f')
    if text <= _LAST[0]:
        stamp = datetime.strptime(_LAST[0], '%Y-%m-%dT%H:%M:%S.%f').replace(tzinfo=timezone.utc)
        text = (stamp + timedelta(microseconds=1)).strftime('%Y-%m-%dT%H:%M:%S.%f')
    _LAST[0] = text
    return text[:19] + '.' + text[20:] + 'Z'


def sign(body):
    raw = body if isinstance(body, bytes) else body.encode()
    return base64.b64encode(hmac.new(VERIFIER.encode(), raw, hashlib.sha256).digest()).decode()


class FakeQbo:
    def __init__(self, country='US', ast=True, multicurrency=False, home='USD', class_tracking=False,
                 locations=False, custom_numbers=True, inventory=False, close_date=None):
        self.ids = itertools.count(100)
        self.data = {}
        self.deleted = []          # (entity, id, time)
        self.calls = []
        self.fail_next = []        # list of (status, code, message) answered once each
        self.refresh_token = 'refresh-1'
        self.access_token = 'access-1'
        self.revoked = False
        self.tokens_issued = 0
        self.uploads = []
        self.sent_emails = []
        self.tb_rows = []
        self.ast_rate = 0.08
        self.company = {'CompanyName': 'Northwind Supply Co.', 'LegalName': 'Northwind Supply Co. LLC',
                        'Country': 'USA' if country == 'US' else {'GB': 'GBR', 'CA': 'CAN', 'AU': 'AUS'}.get(country,
                                                                                                             country),
                        'Email': {'Address': 'books@northwind.example'},
                        'CompanyAddr': {'Line1': '12 Harbor Rd', 'City': 'Newark', 'CountrySubDivisionCode': 'NJ',
                                        'PostalCode': '07105'}}
        self.prefs = {
            'TaxPrefs': {'UsingSalesTax': True, 'PartnerTaxEnabled': ast},
            'CurrencyPrefs': {'MultiCurrencyEnabled': multicurrency, 'HomeCurrency': {'value': home}},
            'AccountingInfoPrefs': {'ClassTrackingPerTxnLine': class_tracking, 'ClassTrackingPerTxn': False,
                                    'TrackDepartments': locations, 'DepartmentTerminology': 'Location',
                                    'FirstMonthOfFiscalYear': 'January', 'BookCloseDate': close_date},
            'SalesFormsPrefs': {'CustomTxnNumbers': custom_numbers},
            'ProductAndServicesPrefs': {'QuantityOnHand': inventory},
        }
        self.country = country
        self._seed()

    # ------------------------------------------------------------------ seed data
    def _seed(self):
        accounts = [
            ('1000', 'Operating Checking', 'Bank', 'Checking'),
            ('1200', 'Accounts Receivable (A/R)', 'Accounts Receivable', 'AccountsReceivable'),
            ('1499', 'Payments to deposit', 'Other Current Asset', 'UndepositedFunds'),
            ('1300', 'Inventory Asset', 'Other Current Asset', 'Inventory'),
            ('2000', 'Accounts Payable (A/P)', 'Accounts Payable', 'AccountsPayable'),
            ('2100', 'Sales Tax Payable', 'Other Current Liability', 'GlobalTaxPayable'),
            ('4000', 'Sales', 'Income', 'SalesOfProductIncome'),
            ('4100', 'Services', 'Income', 'ServiceFeeIncome'),
            ('5000', 'Cost of Goods Sold', 'Cost of Goods Sold', 'SuppliesMaterialsCogs'),
            ('6000', 'Office Expenses', 'Expense', 'OfficeGeneralAdministrativeExpenses'),
            ('6100', 'Inventory Shrinkage', 'Cost of Goods Sold', 'SuppliesMaterialsCogs'),
            ('3000', 'Opening Balance Equity', 'Equity', 'OpeningBalanceEquity'),
        ]
        self.acc = {}
        for number, name, kind, sub in accounts:
            row = self._store('Account', {'Name': name, 'AcctNum': number, 'AccountType': kind, 'AccountSubType': sub,
                                          'Classification': 'Asset', 'CurrentBalance': 0, 'Active': True})
            self.acc[number] = row['Id']
        self.tax_rates = {}
        if self.country == 'US':
            self._store('TaxCode', {'Id': 'TAX', 'Name': 'TAX', 'Taxable': True})
            self._store('TaxCode', {'Id': 'NON', 'Name': 'NON', 'Taxable': False})
            rate = self._store('TaxRate', {'Name': 'NJ State', 'RateValue': 8, 'AgencyRef': {'value': '1'}})
            self.tax_rates['nj'] = rate['Id']
            self._store('TaxCode', {'Name': 'New Jersey', 'Taxable': True,
                                    'SalesTaxRateList': {'TaxRateDetail': [{'TaxRateRef': {'value': rate['Id']}}]}})
        else:
            for name, value in (('VAT 20% (sales)', 20), ('VAT 20% (purchases)', 20), ('Zero rated', 0)):
                self.tax_rates[name] = self._store('TaxRate', {'Name': name, 'RateValue': value,
                                                               'AgencyRef': {'value': '1'}})['Id']
            self._store('TaxCode', {'Name': '20.0% S', 'Taxable': True,
                                    'SalesTaxRateList': {'TaxRateDetail': [{'TaxRateRef': {
                                        'value': self.tax_rates['VAT 20% (sales)']}}]},
                                    'PurchaseTaxRateList': {'TaxRateDetail': [{'TaxRateRef': {
                                        'value': self.tax_rates['VAT 20% (purchases)']}}]}})
            self._store('TaxCode', {'Name': '0.0% Z', 'Taxable': True,
                                    'SalesTaxRateList': {'TaxRateDetail': [{'TaxRateRef': {
                                        'value': self.tax_rates['Zero rated']}}]}})
        self._store('Term', {'Name': 'Net 30', 'DueDays': 30, 'Type': 'STANDARD'})
        self._store('PaymentMethod', {'Name': 'Check', 'Type': 'NON_CREDIT_CARD'})
        self._store('Class', {'Name': 'Projects', 'FullyQualifiedName': 'Projects'})
        self._store('Department', {'Name': 'East', 'FullyQualifiedName': 'East'})

    def _store(self, entity, row):
        row = dict(row)
        row.setdefault('Id', str(next(self.ids)))
        row.setdefault('Active', True)
        row['SyncToken'] = '0'
        row['MetaData'] = {'CreateTime': now_text(), 'LastUpdatedTime': now_text()}
        self.data.setdefault(entity, {})[row['Id']] = row
        return row

    def all(self, entity):
        return list(self.data.get(entity, {}).values())

    def get(self, entity, qbo_id):
        return self.data.get(entity, {}).get(str(qbo_id))

    def account_id(self, number):
        return self.acc[number]

    def tax_code(self, name):
        return next(r['Id'] for r in self.all('TaxCode') if r['Name'] == name)

    # ------------------------------------------------------------------ test helpers
    def add_customer(self, name, email=None, currency=None, **extra):
        row = {'DisplayName': name, 'CompanyName': name, 'Balance': 0}
        if email:
            row['PrimaryEmailAddr'] = {'Address': email}
        if currency:
            row['CurrencyRef'] = {'value': currency}
        row.update(extra)
        return self._store('Customer', row)

    def add_vendor(self, name, email=None, **extra):
        row = {'DisplayName': name, 'CompanyName': name, 'Balance': 0}
        if email:
            row['PrimaryEmailAddr'] = {'Address': email}
        row.update(extra)
        return self._store('Vendor', row)

    def add_item(self, name, price=10.0, sku=None, kind='Service', income='4000', **extra):
        row = {'Name': name, 'Type': kind, 'UnitPrice': price, 'IncomeAccountRef': {'value': self.acc[income]}}
        if sku:
            row['Sku'] = sku
        row.update(extra)
        return self._store('Item', row)

    def add_invoice(self, customer_id, lines, doc=None, entity='Invoice', tax=None, date='2026-11-02', **extra):
        """lines: [(item id, qty, price, tax code)]"""
        payload = {'CustomerRef': {'value': customer_id}, 'TxnDate': date,
                   'Line': [{'DetailType': 'SalesItemLineDetail', 'Amount': round(q * p, 2),
                             'SalesItemLineDetail': {'ItemRef': {'value': i}, 'Qty': q, 'UnitPrice': p,
                                                     'TaxCodeRef': {'value': t}}} for i, q, p, t in lines]}
        if doc:
            payload['DocNumber'] = doc
        if tax is not None:
            payload['TxnTaxDetail'] = {'TotalTax': tax}
        payload.update(extra)
        return self._create(entity, payload)

    def add_bill(self, vendor_id, lines, doc=None, date='2026-11-03', entity='Bill'):
        """lines: [(account number, amount, tax code or None)]"""
        payload = {'VendorRef': {'value': vendor_id}, 'TxnDate': date,
                   'Line': [{'DetailType': 'AccountBasedExpenseLineDetail', 'Amount': a,
                             'AccountBasedExpenseLineDetail': dict({'AccountRef': {'value': self.acc[n]}},
                                                                   **({'TaxCodeRef': {'value': t}} if t else {}))}
                            for n, a, t in lines]}
        if doc:
            payload['DocNumber'] = doc
        return self._create(entity, payload)

    def add_payment(self, customer_id, amount, links, date='2026-11-10', entity='Payment', **extra):
        """links: [(txn id, txn type, amount)]"""
        payload = {('CustomerRef' if entity == 'Payment' else 'VendorRef'): {'value': customer_id},
                   'TotalAmt': amount, 'TxnDate': date,
                   'Line': [{'Amount': a, 'LinkedTxn': [{'TxnId': t, 'TxnType': k}]} for t, k, a in links]}
        if entity == 'Payment':
            payload['DepositToAccountRef'] = {'value': self.acc['1000']}
        else:
            payload.update(PayType='Check', CheckPayment={'BankAccountRef': {'value': self.acc['1000']}})
        payload.update(extra)
        return self._create(entity, payload)

    def touch(self, entity, qbo_id, **changes):
        """Change a record as a QuickBooks user would."""
        row = self.get(entity, qbo_id)
        row.update(changes)
        row['SyncToken'] = str(int(row['SyncToken']) + 1)
        row['MetaData']['LastUpdatedTime'] = now_text()
        return row

    def remove(self, entity, qbo_id):
        self.data[entity].pop(str(qbo_id))
        self.deleted.append((entity, str(qbo_id), now_text()))

    def calls_to(self, method, path_part):
        return [c for c in self.calls if c[0] == method and path_part in c[1]]

    # ------------------------------------------------------------------ transport
    def request(self, method, url, headers, params, body, timeout):
        parsed = urlparse(url)
        params = dict(params or {})
        self.calls.append((method, parsed.path, params, body))
        if self.fail_next:
            status, code, message = self.fail_next.pop(0)
            return self._fault(status, code, message)
        if 'oauth2/v1/tokens/bearer' in url:
            return self._token(body)
        if 'tokens/revoke' in url:
            self.revoked = True
            return 200, {}, b''
        if (headers or {}).get('Authorization') != f'Bearer {self.access_token}':
            return self._fault(401, '3200', 'AuthenticationFailed')
        path = parsed.path.split(f'/v3/company/{REALM}/', 1)[1]
        try:
            return self._route(method, path, params, body)
        except FaultError as exc:
            return self._fault(exc.status, exc.code, exc.message, exc.detail)

    def _token(self, body):
        form = {k: v[0] for k, v in parse_qs(body).items()}
        if form.get('grant_type') == 'authorization_code':
            if form.get('code') != 'good-code':
                return 400, {}, json.dumps({'error': 'invalid_grant'}).encode()
        elif form.get('grant_type') == 'refresh_token':
            if form.get('refresh_token') != self.refresh_token or self.revoked:
                return 400, {}, json.dumps({'error': 'invalid_grant'}).encode()
        self.tokens_issued += 1
        self.access_token = f'access-{self.tokens_issued + 1}'
        self.refresh_token = f'refresh-{self.tokens_issued + 1}'
        return 200, {}, json.dumps({'token_type': 'bearer', 'access_token': self.access_token, 'expires_in': 3600,
                                    'refresh_token': self.refresh_token,
                                    'x_refresh_token_expires_in': 8726400}).encode()

    def _fault(self, status, code, message, detail=''):
        body = {'Fault': {'Error': [{'Message': message, 'Detail': detail or message, 'code': code}],
                          'type': 'ValidationFault'}}
        return status, {'intuit_tid': 'tid-123'}, json.dumps(body).encode()

    def _ok(self, data):
        return 200, {'intuit_tid': 'tid-ok'}, json.dumps(data).encode()

    def _route(self, method, path, params, body):
        parts = path.split('/')
        if path.startswith('companyinfo'):
            return self._ok({'CompanyInfo': self.company})
        if path == 'preferences':
            return self._ok({'Preferences': self.prefs})
        if path == 'query':
            return self._ok({'QueryResponse': self._query(params['query']), 'time': now_text()})
        if path == 'cdc':
            return self._ok(self._cdc(params['entities'].split(','), params['changedSince']))
        if path == 'batch':
            return self._ok(self._batch(json.loads(body)))
        if path == 'upload':
            self.uploads.append(body)
            return self._ok({'AttachableResponse': [{'Attachable': {'Id': str(next(self.ids))}}]})
        if parts[0] == 'reports':
            return self._ok(self._report(parts[1], params))
        entity = self._entity(parts[0])
        if method == 'GET' and len(parts) == 2:
            row = self.get(entity, parts[1])
            if not row:
                raise FaultError(400, '610', 'Object Not Found', 'Another user has deleted this transaction.')
            row = copy.deepcopy(row)
            if params.get('include') == 'invoiceLink':
                row['InvoiceLink'] = f'https://connect.intuit.example/pay/{row["Id"]}'
            return self._ok({entity: row})
        if method == 'GET' and len(parts) == 3 and parts[2] == 'pdf':
            return 200, {}, b'%PDF-1.4 fake'
        if method == 'POST' and len(parts) == 3 and parts[2] == 'send':
            self.sent_emails.append((entity, parts[1], params.get('sendTo')))
            return self._ok({entity: self.get(entity, parts[1])})
        if method == 'POST':
            payload = json.loads(body)
            op = params.get('operation')
            if op == 'delete':
                return self._ok({entity: self._delete(entity, payload)})
            if op == 'void' or params.get('include') == 'void':
                return self._ok({entity: self._void(entity, payload)})
            if payload.get('Id'):
                return self._ok({entity: self._update(entity, payload)})
            return self._ok({entity: self._create(entity, payload)})
        raise FaultError(400, '4000', 'Unsupported')

    def _entity(self, name):
        known = ['Account', 'Customer', 'Vendor', 'Employee', 'Item', 'Invoice', 'CreditMemo', 'Bill', 'VendorCredit',
                 'Payment', 'BillPayment', 'JournalEntry', 'Estimate', 'PurchaseOrder', 'SalesReceipt',
                 'RefundReceipt', 'Purchase', 'Deposit', 'Transfer', 'TaxCode', 'TaxRate', 'Term', 'PaymentMethod',
                 'Class', 'Department', 'InventoryAdjustment', 'Attachable']
        return next(k for k in known if k.lower() == name.lower())

    # ------------------------------------------------------------------ query language (the part used)
    def _query(self, statement):
        match = re.match(r"SELECT (.+?) FROM (\w+)(?: WHERE (.+?))?(?: ORDERBY .+?)?(?: STARTPOSITION (\d+))?"
                         r"(?: MAXRESULTS (\d+))?$", statement.strip())
        what, entity, where, start, size = match.groups()
        rows = [r for r in self.all(entity) if self._matches(r, where)]
        if what.upper().startswith('COUNT'):
            return {'totalCount': len(rows)}
        start = int(start or 1)
        size = int(size or 100)
        page = rows[start - 1:start - 1 + size]
        return {entity: copy.deepcopy(page), 'startPosition': start, 'maxResults': len(page)} if page else {}

    def _value(self, row, field):
        if field == 'PrimaryEmailAddr':
            return (row.get('PrimaryEmailAddr') or {}).get('Address')
        if field == 'Metadata.LastUpdatedTime':
            return row['MetaData']['LastUpdatedTime']
        return row.get(field)

    def _matches(self, row, where):
        if not where:
            return True
        for cond in re.split(r'\s+AND\s+', where):
            listed = re.match(r"([\w.]+)\s+IN\s*\((.*)\)$", cond.strip())
            if listed:
                values = re.findall(r"'((?:\\'|[^'])*)'", listed.group(2))
                if str(self._value(row, listed.group(1))) not in values:
                    return False
                continue
            m = re.match(r"([\w.]+)\s*(=|>=|<=|>|<)\s*'((?:\\'|[^'])*)'", cond.strip())
            field, op, raw = m.groups()
            raw = raw.replace("\\'", "'")
            value = self._value(row, field)
            if value is None:
                return False
            if isinstance(value, (int, float)):
                raw = float(raw)
            text_ops = {'=': value == raw, '>': value > raw, '<': value < raw, '>=': value >= raw, '<=': value <= raw}
            if not text_ops[op]:
                return False
        return True

    def _cdc(self, entities, since):
        since = since.replace('Z', '')
        out = []
        for entity in entities:
            rows = [copy.deepcopy(r) for r in self.all(entity) if r['MetaData']['LastUpdatedTime'][:19] >= since[:19]]
            rows += [{'Id': i, 'status': 'Deleted', 'MetaData': {'LastUpdatedTime': t}} for e, i, t in self.deleted
                     if e == entity and t[:19] >= since[:19]]
            if rows:
                out.append({entity: rows, 'startPosition': 1, 'maxResults': len(rows)})
        return {'CDCResponse': [{'QueryResponse': out or [{}]}], 'time': now_text()}

    # ------------------------------------------------------------------ writes with QuickBooks' rules
    def _check_refs(self, payload):
        def walk(node):
            if isinstance(node, dict):
                for key, value in node.items():
                    if key.endswith('Ref') and isinstance(value, dict) and 'value' in value:
                        target = {'CustomerRef': 'Customer', 'VendorRef': 'Vendor', 'ItemRef': 'Item',
                                  'ClassRef': 'Class', 'DepartmentRef': 'Department', 'TaxCodeRef': 'TaxCode',
                                  'SalesTermRef': 'Term', 'TermRef': 'Term', 'TaxRateRef': 'TaxRate'}.get(key)
                        if key.endswith('AccountRef') or key == 'AccountRef':
                            target = 'Account'
                        if target and not self.get(target, value['value']):
                            raise FaultError(400, '2500', 'Invalid Reference Id', f'{key} {value["value"]}')
                        if target in ('Customer', 'Vendor', 'Item', 'Account') and \
                                self.get(target, value['value']).get('Active') is False:
                            raise FaultError(400, '610', 'Object Not Found',
                                             'Something you are trying to use has been made inactive.')
                    else:
                        walk(value)
            elif isinstance(node, list):
                for item in node:
                    walk(item)
        walk(payload)

    def _check_unique(self, entity, payload, own_id=None):
        if entity in NAME_LISTS:
            name = payload.get('DisplayName')
            for other in NAME_LISTS:
                for row in self.all(other):
                    if row.get('DisplayName') == name and row['Id'] != own_id:
                        raise FaultError(400, '6240', 'Duplicate Name Exists Error',
                                         'The name supplied already exists.')
        if entity in ('Item', 'Account'):
            for row in self.all(entity):
                if row.get('Name') == payload.get('Name') and row['Id'] != own_id:
                    raise FaultError(400, '6240', 'Duplicate Name Exists Error', 'The name supplied already exists.')
        if payload.get('DocNumber') and entity in SALES_DOCS + ('Bill',) + ('JournalEntry',):
            if entity == 'Bill':
                clash = [r for r in self.all(entity) if r.get('DocNumber') == payload['DocNumber'] and
                         r['VendorRef'] == payload.get('VendorRef') and r['Id'] != own_id]
            else:
                clash = [r for r in self.all(entity) if r.get('DocNumber') == payload['DocNumber'] and
                         r['Id'] != own_id]
            if clash:
                raise FaultError(400, '6140', 'Duplicate Document Number Error',
                                 'You must specify a different number. This number has already been used.')

    def _check_closed(self, payload):
        close = self.prefs['AccountingInfoPrefs'].get('BookCloseDate')
        if close and payload.get('TxnDate') and payload['TxnDate'] <= close:
            raise FaultError(400, '6210', 'Account Period Closed',
                             'The account period has closed and the books cannot be updated through the API.')

    def _totals(self, entity, payload):
        subtotal = 0.0
        discount = 0.0
        taxable = 0.0
        for line in payload.get('Line') or []:
            kind = line.get('DetailType')
            if kind in ('SalesItemLineDetail', 'ItemBasedExpenseLineDetail'):
                detail = line[kind]
                qty, price = float(detail.get('Qty') or 1), float(detail.get('UnitPrice') or 0)
                if abs(round(qty * price, 2) - float(line['Amount'])) > 0.011:
                    raise FaultError(400, '6070', 'Amount is not equal to UnitPrice * Qty',
                                     f'Amount {line["Amount"]}, Qty {qty}, UnitPrice {price}')
                subtotal += float(line['Amount'])
                code = (detail.get('TaxCodeRef') or {}).get('value')
                if code and code != 'NON':
                    taxable += float(line['Amount'])
            elif kind == 'AccountBasedExpenseLineDetail':
                subtotal += float(line['Amount'])
            elif kind == 'DiscountLineDetail':
                discount += float(line['Amount'])
        detail = payload.get('TxnTaxDetail') or {}
        if 'TotalTax' in detail:
            tax = float(detail['TotalTax'])
        elif entity in SALES_DOCS and self.country == 'US':
            tax = round((taxable - discount) * self.ast_rate, 2) if taxable else 0.0
        elif entity in SALES_DOCS + PURCHASE_DOCS and self.country != 'US':
            tax = round(taxable * 0.2, 2) if taxable and payload.get('GlobalTaxCalculation') != 'NotApplicable' \
                else 0.0
        else:
            tax = 0.0
        return round(subtotal - discount + tax, 2), tax

    def _tax_detail(self, entity, payload, tax):
        """The tax detail QuickBooks answers with: the total, and with automated sales tax one line per rate."""
        detail = dict(payload.get('TxnTaxDetail') or {}, TotalTax=tax)
        given = 'TotalTax' in (payload.get('TxnTaxDetail') or {})
        if entity in SALES_DOCS and self.country == 'US' and tax and not given:
            taxable = sum(float(ln['Amount']) for ln in payload.get('Line') or []
                          if ln.get('DetailType') == 'SalesItemLineDetail'
                          and (ln['SalesItemLineDetail'].get('TaxCodeRef') or {}).get('value') not in (None, 'NON'))
            detail['TaxLine'] = [{'Amount': tax, 'DetailType': 'TaxLineDetail',
                                  'TaxLineDetail': {'TaxRateRef': {'value': self.tax_rates.get('nj', '1')},
                                                    'PercentBased': True, 'TaxPercent': round(self.ast_rate * 100, 4),
                                                    'NetAmountTaxable': taxable}}]
        return detail

    def _create(self, entity, payload):
        self._check_refs(payload)
        self._check_unique(entity, payload)
        if entity not in ('Customer', 'Vendor', 'Item', 'Account', 'Class', 'Department', 'Term'):
            self._check_closed(payload)
        row = copy.deepcopy(payload)
        if entity == 'Item' and row.get('Type') == 'Inventory' and 'InvStartDate' not in row:
            raise FaultError(400, '2020', 'Required param missing', 'InvStartDate is required for inventory items.')
        if entity in SALES_DOCS + ('Bill', 'VendorCredit', 'PurchaseOrder'):
            total, tax = self._totals(entity, payload)
            row['TotalAmt'] = total
            row['TxnTaxDetail'] = self._tax_detail(entity, payload, tax)
            if entity in ('Invoice', 'Bill', 'CreditMemo', 'VendorCredit'):
                row['Balance'] = total
            if not row.get('DocNumber') and entity in ('Invoice', 'CreditMemo') and \
                    not self.prefs['SalesFormsPrefs']['CustomTxnNumbers']:
                row['DocNumber'] = str(1000 + len(self.all(entity)))
        if entity == 'JournalEntry':
            debit = sum(ln['Amount'] for ln in row['Line'] if ln['JournalEntryLineDetail']['PostingType'] == 'Debit')
            credit = sum(ln['Amount'] for ln in row['Line'] if ln['JournalEntryLineDetail']['PostingType'] == 'Credit')
            if abs(debit - credit) > 0.005:
                raise FaultError(400, '6000', 'Business Validation Error', 'Journal entry is not balanced.')
            for line in row['Line']:
                detail = line['JournalEntryLineDetail']
                account = self.get('Account', detail['AccountRef']['value'])
                if account['AccountType'] in ('Accounts Receivable', 'Accounts Payable') and not detail.get('Entity'):
                    raise FaultError(400, '6000', 'Business Validation Error',
                                     'When you use Accounts Receivable, you must choose a customer.')
        if entity in ('Payment', 'BillPayment'):
            applied = 0.0
            for line in row.get('Line') or []:
                for linked in line.get('LinkedTxn') or []:
                    target = self.get(linked['TxnType'], linked['TxnId'])
                    if not target:
                        raise FaultError(400, '2500', 'Invalid Reference Id', linked['TxnId'])
                    target['Balance'] = round(target['Balance'] - float(line['Amount']), 2)
                    if linked['TxnType'] in ('Invoice', 'Bill'):
                        applied += float(line['Amount'])
            row['UnappliedAmt'] = round(float(row.get('TotalAmt') or 0) - applied, 2) if entity == 'Payment' else 0
        return self._store(entity, row)

    def _update(self, entity, payload):
        row = self.get(entity, payload['Id'])
        if not row:
            raise FaultError(400, '610', 'Object Not Found', 'Another user has deleted this transaction.')
        if str(payload.get('SyncToken')) != row['SyncToken']:
            raise FaultError(400, '5010', 'Stale Object Error',
                             'You and another user were working on this at the same time.')
        self._check_refs(payload)
        check = dict(row, **payload)
        self._check_unique(entity, check, own_id=row['Id'])
        changes = {k: v for k, v in payload.items() if k not in ('sparse', 'Id', 'SyncToken')}
        if 'CurrencyRef' in changes and entity in NAME_LISTS and changes['CurrencyRef'] != row.get('CurrencyRef'):
            raise FaultError(400, '6000', 'Business Validation Error', 'The currency of a name cannot change.')
        row.update(copy.deepcopy(changes))
        if entity in SALES_DOCS + ('Bill', 'VendorCredit') and 'Line' in changes:
            source = dict(row)
            if 'TxnTaxDetail' not in changes:
                # like QuickBooks: without a tax amount sent, the tax is worked out again
                source.pop('TxnTaxDetail', None)
            total, tax = self._totals(entity, source)
            paid = row.get('TotalAmt', total) - row.get('Balance', total)
            row['TotalAmt'] = total
            row['TxnTaxDetail'] = self._tax_detail(entity, source, tax)
            if 'Balance' in row:
                row['Balance'] = round(total - paid, 2)
        row['SyncToken'] = str(int(row['SyncToken']) + 1)
        row['MetaData']['LastUpdatedTime'] = now_text()
        return copy.deepcopy(row)

    def _delete(self, entity, payload):
        row = self.get(entity, payload['Id'])
        if not row:
            raise FaultError(400, '610', 'Object Not Found', 'Another user has deleted this transaction.')
        if str(payload.get('SyncToken')) != row['SyncToken']:
            raise FaultError(400, '5010', 'Stale Object Error', 'Stale')
        self.remove(entity, row['Id'])
        return {'Id': row['Id'], 'status': 'Deleted'}

    def _void(self, entity, payload):
        row = self.get(entity, payload['Id'])
        if str(payload.get('SyncToken')) != row['SyncToken']:
            raise FaultError(400, '5010', 'Stale Object Error', 'Stale')
        row.update(Balance=0, TotalAmt=0, PrivateNote='Voided')
        for line in row.get('Line') or []:
            line['Amount'] = 0
        row['SyncToken'] = str(int(row['SyncToken']) + 1)
        row['MetaData']['LastUpdatedTime'] = now_text()
        return copy.deepcopy(row)

    def _batch(self, body):
        answers = []
        for item in body['BatchItemRequest']:
            entity = next(k for k in item if k not in ('bId', 'operation'))
            try:
                row = self._create(entity, item[entity]) if item['operation'] == 'create' else \
                    self._update(entity, item[entity])
                answers.append({'bId': item['bId'], entity: row})
            except FaultError as exc:
                answers.append({'bId': item['bId'], 'Fault': {'Error': [{'Message': exc.message, 'code': exc.code,
                                                                         'Detail': exc.detail}]}})
        return {'BatchItemResponse': answers}

    def _report(self, name, params):
        if name == 'TrialBalance':
            rows = [{'ColData': [{'value': label, 'id': acc}, {'value': f'{debit:.2f}' if debit else ''},
                                 {'value': f'{credit:.2f}' if credit else ''}], 'type': 'Data'}
                    for label, acc, debit, credit in self.tb_rows]
            return {'Header': {'ReportName': 'TrialBalance'},
                    'Columns': {'Column': [{'ColTitle': ''}, {'ColTitle': 'Debit'}, {'ColTitle': 'Credit'}]},
                    'Rows': {'Row': rows}}
        return {'Header': {'ReportName': name},
                'Columns': {'Column': [{'ColTitle': ''}, {'ColTitle': 'Total'}]},
                'Rows': {'Row': [{'type': 'Section', 'Header': {'ColData': [{'value': 'Income'}, {'value': ''}]},
                                  'Rows': {'Row': [{'type': 'Data', 'ColData': [
                                      {'value': 'Sales', 'id': self.acc['4000']}, {'value': '1500.00'}]}]},
                                  'Summary': {'ColData': [{'value': 'Total Income'}, {'value': '1500.00'}]}},
                                 {'type': 'Section', 'Summary': {'ColData': [{'value': 'Net Income'},
                                                                             {'value': '1500.00'}]}}]}}


class FaultError(Exception):
    def __init__(self, status, code, message, detail=''):
        super().__init__(message)
        self.status, self.code, self.message, self.detail = status, code, message, detail
