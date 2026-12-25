"""Odoo to QuickBooks: contacts, items, invoices, bills, payments, applied credits, journal entries,
estimates, purchase orders, stock adjustments and voids. Every builder works from the options on the
QuickBooks company, so the same code serves US sales tax and VAT or GST companies."""
import logging
from collections import defaultdict

from odoo import _, api, fields, models
from odoo.exceptions import UserError
from odoo.tools import float_is_zero, float_round

from .qbo_extra import tracked
from ..lib.client import QboError, new_request_id, quote, ref
from .qbo_binding import fingerprint
from .qbo_job import JobError, NeedsAttention

_logger = logging.getLogger(__name__)

MOVE_ENTITY = {'out_invoice': 'Invoice', 'out_refund': 'CreditMemo', 'in_invoice': 'Bill', 'in_refund': 'VendorCredit'}
MAX_DOC_NUMBER = 21
# documents looked for in QuickBooks before one is created
LOOKUP_ENTITIES = ('Invoice', 'CreditMemo', 'Bill', 'VendorCredit', 'Estimate', 'PurchaseOrder')


def clip(text, size):
    return (text or '').strip()[:size] or None


def money(value):
    return float_round(value or 0.0, precision_digits=2)


class QboExport(models.AbstractModel):
    _name = 'qbo.export'
    _description = 'QuickBooks sending'

    # ================================================================== contacts
    def _partner_side(self, kind):
        return 'Vendor' if kind == 'vendor' else 'Customer'

    def _display_name(self, connection, partner):
        name = (partner.name or partner.display_name or '').replace(':', '-').strip()
        if connection.name_format == 'company_name' and partner.parent_id and not partner.is_company:
            name = f'{partner.parent_id.name}: {partner.name}'.replace(':', ' -', 1)
        elif connection.name_format == 'name_ref' and partner.ref:
            name = f'{name} ({partner.ref})'
        return name[:100] or _('Contact %s', partner.id)

    def _address(self, partner):
        if not partner:
            return None
        address = {'Line1': clip(partner.street, 500), 'Line2': clip(partner.street2, 500),
                   'City': clip(partner.city, 255), 'CountrySubDivisionCode': clip(partner.state_id.code, 255),
                   'PostalCode': clip(partner.zip, 30), 'Country': clip(partner.country_id.code, 255)}
        address = {k: v for k, v in address.items() if v}
        return address or None

    def _partner_payload(self, connection, partner, side, currency=None, binding=None):
        partner = partner.commercial_partner_id if partner.commercial_partner_id else partner
        payload = {'DisplayName': self._display_name(connection, partner)}
        if partner.is_company:
            payload['CompanyName'] = clip(partner.name, 100)
        else:
            parts = (partner.name or '').split(' ', 1)
            payload['GivenName'] = clip(parts[0], 100)
            if len(parts) > 1:
                payload['FamilyName'] = clip(parts[1], 100)
            if partner.parent_id:
                payload['CompanyName'] = clip(partner.parent_id.name, 100)
        if partner.email:
            payload['PrimaryEmailAddr'] = {'Address': partner.email.split(',')[0].strip()[:100]}
        if partner.phone:
            payload['PrimaryPhone'] = {'FreeFormNumber': partner.phone[:30]}
        if 'mobile' in partner._fields and partner.mobile:
            payload['Mobile'] = {'FreeFormNumber': partner.mobile[:30]}
        if partner.website:
            payload['WebAddr'] = {'URI': partner.website[:1000]}
        billing = self._address(partner)
        if billing:
            payload['BillAddr'] = billing
        shipping = partner.child_ids.filtered(lambda c: c.type == 'delivery')[:1]
        if side == 'Customer' and shipping:
            payload['ShipAddr'] = self._address(shipping)
        notes = []
        if partner.vat and connection.send_tax_id != 'none':
            if side == 'Vendor' and connection.send_tax_id == 'field':
                payload['TaxIdentifier'] = partner.vat[:20]
            elif connection.send_tax_id == 'field' and connection.qbo_country == 'IN':
                payload['GSTIN'] = partner.vat[:15]
            elif connection.send_tax_id == 'field' and connection.qbo_country and not connection.is_us:
                payload['PrimaryTaxIdentifier'] = partner.vat[:20]
            else:
                notes.append(_('Tax ID: %s', partner.vat))
        if connection.qbo_country == 'IN' and connection.send_tax_id == 'field':
            payload['GSTRegistrationType'] = partner.qbo_gst_type or (
                'GST_REG_REG' if partner.vat else 'CONSUMER' if partner.country_id.code in (False, 'IN') else 'OVERSEAS')
        if partner.comment:
            from odoo.tools import html2plaintext
            notes.append(html2plaintext(partner.comment))
        if notes:
            payload['Notes'] = '\n'.join(notes)[:2000]
        term = partner.property_supplier_payment_term_id if side == 'Vendor' else partner.property_payment_term_id
        term_id = self.env['qbo.term.map'].for_term(connection, term)
        if term_id:
            payload['TermRef' if side == 'Vendor' else 'SalesTermRef'] = ref(term_id)
        if side == 'Customer' and connection.is_us:
            if partner.qbo_tax_exemption:
                payload['Taxable'] = False
                payload['TaxExemptionReasonId'] = int(partner.qbo_tax_exemption)
                if partner.qbo_resale_number:
                    payload['ResaleNum'] = partner.qbo_resale_number[:16]
            else:
                payload['Taxable'] = True
        if not partner.active:
            payload['Active'] = False
        if not binding and currency:
            payload['CurrencyRef'] = ref(currency)
        self.env['qbo.field.map'].apply_out(connection, side.lower(), partner, payload)
        return payload

    def _qbo_type(self, side, currency):
        return f'{side}.{currency}' if currency else side

    def ensure_partner(self, connection, partner, side, currency=None):
        """QuickBooks ID of the customer or vendor for this Odoo contact, made when missing."""
        partner = partner.commercial_partner_id or partner
        if currency and connection.currency_customers == 'home':
            currency = None
        qbo_type = self._qbo_type(side, currency)
        binding = self.env['qbo.binding'].lookup(connection, partner, qbo_type)
        if binding:
            return binding.qbo_id
        data = self._send_partner(connection, partner, side, currency)
        return str(data['Id'])

    def _find_existing_partner(self, connection, client, partner, side, name, currency):
        found = []
        mode = connection.partner_match
        email = (partner.email or '').split(',')[0].strip()
        if mode in ('email', 'email_name', 'vat') and email:
            try:
                found = client.find(side, f"PrimaryEmailAddr = '{quote(email)}'")
            except QboError as exc:
                if exc.kind != 'rejected':
                    raise
        if not found and mode in ('name', 'email_name', 'vat'):
            found = client.find(side, f"DisplayName = '{quote(name)}'")
        if currency:
            found = [f for f in found if (f.get('CurrencyRef') or {}).get('value') == currency]
        else:
            home = (connection.home_currency_id or connection.company_id.currency_id).name
            found = [f for f in found if (f.get('CurrencyRef') or {}).get('value', home) == home]
        return found[0] if found else None

    def _send_partner(self, connection, partner, side, currency=None, force=False):
        client = connection._client()
        qbo_type = self._qbo_type(side, currency)
        Binding = self.env['qbo.binding']
        binding = Binding.lookup(connection, partner, qbo_type)
        payload = self._partner_payload(connection, partner, side, currency, binding)
        if binding:
            if not force and binding.sent_hash == fingerprint(payload):
                return {'Id': binding.qbo_id, 'SyncToken': binding.sync_token}
            current = self._check_conflict(connection, client, binding, partner, side)
            if current is None:
                return {'Id': binding.qbo_id}
            payload.update(Id=binding.qbo_id, SyncToken=current.get('SyncToken', binding.sync_token))
            data = self._update(client, side, payload, binding)
            Binding.link(connection, partner, qbo_type, data, sent=payload)
            return data
        existing = self._find_existing_partner(connection, client, partner, side, payload['DisplayName'], currency)
        if existing:
            Binding.link(connection, partner, qbo_type, existing, origin='qbo')
            return existing
        suffix = (connection.vendor_suffix if side == 'Vendor' else connection.customer_suffix) or ''
        if currency and connection.currency_customers == 'per_currency':
            payload['DisplayName'] = f"{payload['DisplayName'][:90]} ({currency})"
        for attempt in range(3):
            try:
                data = client.create(side, payload, request_id=new_request_id(connection.id, side, partner.id,
                                                                              currency, attempt))
                break
            except QboError as exc:
                if exc.kind != 'duplicate_name' or attempt == 2:
                    raise
                extra = suffix if attempt == 0 and suffix else f' {partner.id}'
                payload['DisplayName'] = f"{payload['DisplayName'][:100 - len(extra)]}{extra}"
        Binding.link(connection, partner, qbo_type, data, sent=payload)
        return data

    def _check_conflict(self, connection, client, binding, record, side):
        """Read the QuickBooks record when the policy asks for it. None means: do not send."""
        if connection.conflict_policy == 'odoo' or self.env.context.get('qbo_force_out'):
            return {'SyncToken': binding.sync_token}
        current = client.read(side, binding.qbo_id)
        changed = (current.get('MetaData') or {}).get('LastUpdatedTime')
        if not changed or changed == binding.qbo_updated:
            return current
        if connection.conflict_policy == 'qbo':
            self.env['qbo.import'].apply_record(connection, side, current, force=True)
            return None
        if connection.conflict_policy == 'newest':
            qbo_time = fields.Datetime.to_datetime(changed[:19].replace('T', ' '))
            if qbo_time and record.write_date and qbo_time > record.write_date:
                self.env['qbo.import'].apply_record(connection, side, current, force=True)
                return None
            return current
        raise JobError(_('%s changed in Odoo and in QuickBooks since the last sync.', record.display_name),
                       'conflict')

    def _update(self, client, entity, payload, binding):
        try:
            return client.update(entity, payload)
        except QboError as exc:
            if exc.kind != 'stale':
                raise
            fresh = client.read(entity, binding.qbo_id)
            payload['SyncToken'] = fresh.get('SyncToken')
            return client.update(entity, payload)

    def _job_partner(self, job):
        partner = job.record()
        if not partner:
            return _('Contact removed.')
        side = self._partner_side(job.kind)
        currency = (job.payload_data() or {}).get('currency')
        data = self._send_partner(job.connection_id, partner, side, currency,
                                  force=bool(self.env.context.get('qbo_force_out')))
        return _('%(side)s %(id)s', side=side, id=data.get('Id'))

    # ================================================================== items
    def _item_name(self, connection, product):
        name = product.name or ''
        code = product.default_code or ''
        if connection.item_name_format == 'code_name' and code:
            name = f'[{code}] {name}'
        elif connection.item_name_format == 'code' and code:
            name = code
        if product.product_template_attribute_value_ids:
            values = ', '.join(product.product_template_attribute_value_ids.mapped('name'))
            if connection.item_name_format != 'code' or not code:
                name = f'{name} ({values})'
        return name.replace(':', '-').replace('\n', ' ').strip()[:100]

    def _product_accounts(self, product):
        accounts = product.product_tmpl_id.get_product_accounts()
        return accounts.get('income'), accounts.get('expense'), accounts.get('stock_valuation')

    def _item_type(self, connection, product):
        """Service, NonInventory or Inventory: the product, then its category, then the company option."""
        storable = getattr(product, 'is_storable', False)
        chosen = product.product_tmpl_id.qbo_item_type or product.categ_id.qbo_item_type
        if chosen:
            if chosen == 'Inventory' and not (storable and connection.inventory_on):
                # QuickBooks only counts stock it can track, and Odoo only counts stored products
                return 'NonInventory'
            return chosen
        if product.type == 'service':
            return 'Service'
        if storable and connection.storable_as == 'inventory' and connection.inventory_on:
            return 'Inventory'
        return 'NonInventory'

    def _inventory_start(self, connection):
        """QuickBooks refuses inventory documents dated before the item start date: start with the sync."""
        today = fields.Date.context_today(self)
        return min(connection.sync_from, today) if connection.sync_from else today

    def _item_payload(self, connection, product, binding=None):
        Accounts = self.env['qbo.account.map']
        income, expense, valuation = self._product_accounts(product)
        item_type = self._item_type(connection, product)
        payload = {'Name': self._item_name(connection, product)}
        if product.default_code:
            payload['Sku'] = product.default_code[:100]
        if not binding:
            payload['Type'] = item_type
        if income:
            payload['IncomeAccountRef'] = ref(Accounts.for_account(connection, income))
        if expense:
            payload['ExpenseAccountRef'] = ref(Accounts.for_account(connection, expense))
        if product.description_sale:
            payload['Description'] = product.description_sale[:4000]
        if product.description_purchase:
            payload['PurchaseDesc'] = product.description_purchase[:1000]
        if connection.export_sale_price:
            payload['UnitPrice'] = product.lst_price
        if connection.export_cost:
            payload['PurchaseCost'] = product.standard_price
        mode = connection.effective_tax_mode()
        if mode in ('ast', 'us_code'):
            payload['Taxable'] = bool(product.taxes_id.filtered(lambda t: t.amount))
        else:
            sale_code = self.env['qbo.tax.map'].for_taxes(connection, product.taxes_id.filtered(
                lambda t: t.company_id == connection.company_id), 'sale')
            purchase_code = self.env['qbo.tax.map'].for_taxes(connection, product.supplier_taxes_id.filtered(
                lambda t: t.company_id == connection.company_id), 'purchase')
            if sale_code:
                payload['SalesTaxCodeRef'] = ref(sale_code.qbo_id)
            if purchase_code:
                payload['PurchaseTaxCodeRef'] = ref(purchase_code.qbo_id)
        if item_type == 'Inventory':
            mapped = Accounts.for_account(connection, valuation, required=False) if valuation else None
            if mapped:
                payload['AssetAccountRef'] = ref(mapped)
            elif valuation and not connection.inventory_asset_account_id:
                Accounts.for_account(connection, valuation)  # says which account to map
            elif connection.inventory_asset_account_id:
                payload['AssetAccountRef'] = ref(connection.inventory_asset_account_id.qbo_id)
            else:
                raise JobError(_('%s is an inventory item, and QuickBooks needs an asset account for it. Set a stock '
                                 'valuation account on its category, or the inventory asset account on the '
                                 'QuickBooks company.', product.display_name), 'not_mapped')
            if not binding:
                payload['TrackQtyOnHand'] = True
                payload['QtyOnHand'] = max(product.with_company(connection.company_id).qty_available, 0.0)
                payload['InvStartDate'] = fields.Date.to_string(self._inventory_start(connection))
        if connection.item_category_mode == 'category' and product.categ_id:
            parent = self._ensure_item_category(connection, product.categ_id)
            if parent:
                payload['SubItem'] = True
                payload['ParentRef'] = ref(parent)
        if not product.active or not product.sale_ok and not product.purchase_ok:
            payload['Active'] = bool(product.active)
        self.env['qbo.field.map'].apply_out(connection, 'item', product, payload)
        return payload

    def _ensure_item_category(self, connection, category):
        binding = self.env['qbo.binding'].lookup(connection, category, 'Item')
        if binding:
            return binding.qbo_id
        client = connection._client()
        name = (category.name or '').replace(':', '-')[:100]
        found = client.find('Item', f"Name = '{quote(name)}' AND Type = 'Category'")
        data = found[0] if found else client.create('Item', {'Name': name, 'Type': 'Category'})
        self.env['qbo.binding'].link(connection, category, 'Item', data)
        return str(data['Id'])

    def ensure_item(self, connection, product=None, account=None):
        """The QuickBooks item for a sales line, following the item mode of the company."""
        Binding = self.env['qbo.binding']
        if connection.item_mode == 'single' or (not product and not account):
            binding = Binding.lookup(connection, connection, 'Item')
            if binding:
                return binding.qbo_id
            return self._send_simple_item(connection, connection, connection.single_item_name or _('Sales'),
                                          account)
        if connection.item_mode == 'category' and product and product.categ_id:
            category = product.categ_id
            binding = Binding.lookup(connection, category, 'Item')
            if binding:
                return binding.qbo_id
            income = self._product_accounts(product)[0] or category.property_account_income_categ_id
            return self._send_simple_item(connection, category, category.complete_name or category.name, income,
                                          item_type=self._category_item_type(category))
        if connection.item_mode == 'account' or not product:
            account = account or (self._product_accounts(product)[0] if product else None)
            if not account:
                raise JobError(_('No income account on the line, so no item can be chosen.'), 'not_mapped')
            binding = Binding.lookup(connection, account, 'Item')
            if binding:
                return binding.qbo_id
            return self._send_simple_item(connection, account, f'{account.code or ""} {account.name}'.strip(),
                                          account)
        binding = Binding.lookup(connection, product, 'Item')
        if binding:
            return binding.qbo_id
        return str(self._send_item(connection, product)['Id'])

    def _category_item_type(self, category):
        # one item stands for many products, so it never tracks quantity
        return 'NonInventory' if category.qbo_item_type in ('NonInventory', 'Inventory') else 'Service'

    def _send_simple_item(self, connection, record, name, account, item_type='Service'):
        client = connection._client()
        name = name.replace(':', '-')[:100]
        found = client.find('Item', f"Name = '{quote(name)}'")
        if found:
            data = found[0]
        else:
            payload = {'Name': name, 'Type': item_type}
            if account:
                payload['IncomeAccountRef'] = ref(self.env['qbo.account.map'].for_account(connection, account))
            else:
                income = self.env['qbo.account.map'].search([('connection_id', '=', connection.id),
                                                             ('account_type', '=', 'Income'),
                                                             ('active_in_qbo', '=', True)], limit=1)
                if not income:
                    raise JobError(_('QuickBooks has no income account to use for the item.'), 'not_mapped')
                payload['IncomeAccountRef'] = ref(income.qbo_id)
            data = client.create('Item', payload)
        self.env['qbo.binding'].link(connection, record, 'Item', data)
        return str(data['Id'])

    def _find_existing_item(self, connection, client, product, name):
        mode = connection.product_match
        found = []
        if mode in ('sku', 'sku_name', 'barcode') and product.default_code:
            found = client.find('Item', f"Sku = '{quote(product.default_code)}'")
        if not found and mode in ('name', 'sku_name'):
            found = client.find('Item', f"Name = '{quote(name)}'")
        return found[0] if found else None

    def _send_item(self, connection, product, force=False):
        client = connection._client()
        Binding = self.env['qbo.binding']
        binding = Binding.lookup(connection, product, 'Item')
        payload = self._item_payload(connection, product, binding)
        if binding:
            if not force and binding.sent_hash == fingerprint(payload):
                return {'Id': binding.qbo_id}
            current = self._check_conflict(connection, client, binding, product, 'Item')
            if current is None:
                return {'Id': binding.qbo_id}
            payload.update(Id=binding.qbo_id, SyncToken=current.get('SyncToken', binding.sync_token))
            data = self._update(client, 'Item', payload, binding)
            Binding.link(connection, product, 'Item', data, sent=payload)
            return data
        existing = self._find_existing_item(connection, client, product, payload['Name'])
        if existing:
            Binding.link(connection, product, 'Item', existing, origin='qbo')
            return existing
        for attempt in range(2):
            try:
                data = client.create('Item', payload, request_id=new_request_id(connection.id, 'Item', product.id,
                                                                                attempt))
                break
            except QboError as exc:
                if exc.kind != 'duplicate_name' or attempt:
                    raise
                payload['Name'] = f"{payload['Name'][:90]} ({product.id})"
        Binding.link(connection, product, 'Item', data, sent=payload)
        return data

    def _job_item(self, job):
        product = job.record()
        if not product:
            return _('Product removed.')
        if job.connection_id.item_mode != 'product':
            return _('Items follow the income accounts or one item: nothing to send for a product.')
        data = self._send_item(job.connection_id, product, force=bool(self.env.context.get('qbo_force_out')))
        return _('Item %s', data.get('Id'))

    # ================================================================== shared document parts
    def _doc_number(self, connection, number):
        if connection.doc_number_mode == 'qbo' or not number:
            return None
        if connection.doc_number_mode == 'prefix' and connection.doc_number_prefix:
            number = f'{connection.doc_number_prefix}{number}'
        return number[-MAX_DOC_NUMBER:] if len(number) > MAX_DOC_NUMBER else number

    def _rate(self, move_or_payment, amount, amount_company):
        if not amount:
            return None
        return abs(amount_company / amount) if amount_company else None

    def _dimensions(self, connection, distribution):
        Dim = self.env['qbo.dimension.map']
        out = {}
        if connection.class_tracking != 'none':
            class_id = Dim.for_distribution(connection, distribution, 'class')
            if class_id:
                out['ClassRef'] = ref(class_id)
        if connection.location_tracking:
            location = Dim.for_distribution(connection, distribution, 'location')
            if location:
                out['DepartmentRef'] = ref(location)
        return out

    def _tax_code(self, connection, taxes, use):
        mode = connection.effective_tax_mode()
        if mode in ('ast', 'us_code'):
            return 'TAX' if taxes.filtered(lambda t: t.amount or t.amount_type != 'percent') else 'NON'
        entry = self.env['qbo.tax.map'].for_taxes(connection, taxes, use)
        if not entry:
            names = ', '.join(taxes.mapped('name')) or _('no tax')
            raise JobError(_('The Odoo taxes "%s" are not mapped to a QuickBooks tax code.', names), 'not_mapped')
        return entry.qbo_id

    def _tax_totals(self, move):
        """Tax amount and base per Odoo tax, in the document currency."""
        totals = defaultdict(lambda: [0.0, 0.0])
        sign = -1 if move.is_inbound() else 1
        for line in move.line_ids.filtered('tax_line_id'):
            totals[line.tax_line_id][0] += sign * line.amount_currency
        for line in move.invoice_line_ids.filtered(lambda ln: ln.display_type == 'product'):
            for tax in line.tax_ids.flatten_taxes_hierarchy():
                totals[tax][1] += line.price_subtotal
        return totals

    def _txn_tax_detail(self, connection, move, use):
        mode = connection.effective_tax_mode()
        if not connection.send_tax_amount or self.env.context.get('qbo_tax_lookup'):
            return None
        total_tax = money(abs(move.amount_tax))
        if mode == 'ast':
            return {'TotalTax': total_tax}
        if mode == 'us_code':
            taxes = move.invoice_line_ids.tax_ids
            code = self.env['qbo.tax.map'].search([('connection_id', '=', connection.id), ('pseudo', '=', False),
                                                   ('sale_tax_ids', 'in', taxes.ids), ('active_in_qbo', '=', True)],
                                                  limit=1) if taxes else None
            detail = {'TotalTax': total_tax}
            if code:
                detail['TxnTaxCodeRef'] = ref(code.qbo_id)
            elif total_tax:
                raise JobError(_('The sales taxes of %s are not mapped to a QuickBooks tax code.', move.name),
                               'not_mapped')
            return detail
        tax_lines = []
        Map = self.env['qbo.tax.map']
        for tax, (amount, base) in self._tax_totals(move).items():
            entry = Map.for_taxes(connection, tax, use)
            rates = entry.rates(use) if entry else []
            if not rates:
                continue
            rate_sum = sum(r['rate'] for r in rates) or 1.0
            for rate in rates:
                share = amount * (rate['rate'] / rate_sum) if len(rates) > 1 else amount
                tax_lines.append({'Amount': money(abs(share)), 'DetailType': 'TaxLineDetail',
                                  'TaxLineDetail': {'TaxRateRef': ref(rate['id']), 'PercentBased': True,
                                                    'TaxPercent': rate['rate'], 'NetAmountTaxable': money(abs(base))}})
        return {'TotalTax': total_tax, 'TaxLine': tax_lines} if tax_lines else {'TotalTax': total_tax}

    def _lookup_taxes(self, line, taxes):
        """Asking QuickBooks for the US sales tax: a line counts as taxable when it, or its product, has a sales
        tax, so QuickBooks works out the amount."""
        if taxes or not self.env.context.get('qbo_tax_lookup') or not line.product_id:
            return taxes
        return line.product_id.taxes_id.filtered(lambda t: t.company_id == line.company_id)

    # ================================================================== US sales tax worked out by QuickBooks
    def _qbo_lines_for(self, items):
        """The Odoo lines in the order of the QuickBooks item lines (same rule as _sales_lines)."""
        out = []
        for item in items:
            if item['kind'] != 'product':
                continue
            if float_is_zero(item['quantity'] or 0.0, precision_digits=6) and \
                    float_is_zero(money(item['subtotal']), precision_digits=2):
                continue
            out.append(item['line'])
        return out

    def _qbo_tax(self, connection, record, data):
        """The sales tax QuickBooks worked out, as an Odoo tax, and which Odoo lines it falls on."""
        detail = data.get('TxnTaxDetail') or {}
        total_tax = float(detail.get('TotalTax') or 0.0)
        qbo_lines = [ln for ln in data.get('Line') or [] if ln.get('DetailType') == 'SalesItemLineDetail']
        taxable = [ln for ln in qbo_lines if (ln['SalesItemLineDetail'].get('TaxCodeRef') or {}).get('value')
                   not in (None, 'NON')]
        base = sum(float(ln.get('Amount') or 0.0) for ln in taxable)
        percents = [float((t.get('TaxLineDetail') or {}).get('TaxPercent') or 0.0) for t in detail.get('TaxLine') or []]
        if percents and any(percents):
            percent = round(sum(percents), 4)
        elif base:
            percent = round(total_tax / base * 100.0, 4)
        else:
            percent = 0.0
        flags = [ln in taxable for ln in qbo_lines]
        tax = self.env['account.tax']
        if percent and total_tax:
            company = record.company_id
            Tax = self.env['account.tax'].with_company(company)
            tax = Tax.search([('company_id', '=', company.id), ('type_tax_use', '=', 'sale'),
                              ('amount_type', '=', 'percent'), ('amount', '=', percent),
                              ('price_include_override', 'in', (False, 'tax_excluded'))], limit=1)
            if not tax:
                tax = Tax.create({'name': _('Sales tax %s%% (QuickBooks)', f'{percent:g}'), 'amount': percent,
                                  'amount_type': 'percent', 'type_tax_use': 'sale', 'company_id': company.id,
                                  'description': f'{percent:g}%'})
        return tax, flags, total_tax

    def _set_line_taxes(self, connection, record, lines, flags, tax):
        if len(lines) != len(flags):
            raise UserError(_('The lines of %s no longer match the QuickBooks document. Send it again, then retry.',
                              record.display_name))
        # with automated sales tax every Odoo sales tax stands for the US sales tax: replace them
        sale_taxes = self.env['account.tax'].search([('company_id', '=', record.company_id.id),
                                                     ('type_tax_use', '=', 'sale')])
        for line, taxable in zip(lines, flags):
            others = line.tax_ids - sale_taxes
            line.tax_ids = [(6, 0, (others | (tax if taxable else self.env['account.tax'])).ids)]

    def tax_from_qbo(self, connection, record):
        """Put the US sales tax QuickBooks worked out on the Odoo invoice or quotation."""
        if connection.effective_tax_mode() != 'ast':
            raise UserError(_('Only QuickBooks companies with US automated sales tax work out the tax themselves.'))
        client = connection._client()
        Binding = self.env['qbo.binding']
        if record._name == 'sale.order':
            if record.state not in ('draft', 'sent'):
                raise UserError(_('Only a quotation that is not confirmed can take another tax.'))
            job = self.env['qbo.job'].enqueue(connection, 'estimate', record, topic='button', delay=0)
            job.with_context(qbo_force_out=True, qbo_tax_lookup=True).run()
            if job.state == 'attention':
                raise UserError(job.message)
            binding = Binding.lookup(connection, record, 'Estimate')
            items = self._order_items(record)
            entity = 'Estimate'
        else:
            entity = MOVE_ENTITY.get(record.move_type)
            if entity not in ('Invoice', 'CreditMemo'):
                raise UserError(_('Only invoices and credit notes carry US sales tax.'))
            if record.state != 'posted':
                raise UserError(_('Post %s first; QuickBooks works out the tax of a posted document.',
                                  record.display_name))
            if record.payment_state not in ('not_paid', False):
                raise UserError(_('%s is already paid in part; change the tax by hand.', record.display_name))
            # send it again so QuickBooks works out the tax itself, the lines marked taxable from the products
            job = self.queue_record(connection, record, forced=True, topic='button')
            job.with_context(qbo_force_out=True, qbo_tax_lookup=True).run()
            binding = Binding.lookup(connection, record, entity)
            if not binding:
                raise UserError(job.message or _('%s could not be sent to QuickBooks.', record.display_name))
            items = self._move_lines(record)
        data = client.read(entity, binding.qbo_id)
        tax, flags, total_tax = self._qbo_tax(connection, record, data)
        lines = self._qbo_lines_for(items)
        ctx = dict(self.env.context, qbo_syncing=True)
        if record._name == 'account.move':
            was_posted = record.state == 'posted'
            if was_posted:
                record.with_context(ctx).button_draft()
            self._set_line_taxes(connection, record.with_context(ctx), [ln.with_context(ctx) for ln in lines],
                                 flags, tax)
            if was_posted:
                record.with_context(ctx).action_post()
            total = float(data.get('TotalAmt') or 0.0)
            ok = float_is_zero(record.amount_total - total, precision_rounding=record.currency_id.rounding or 0.01)
            record.with_context(ctx).write({'qbo_state': 'sent' if ok else 'mismatch', 'qbo_error': False if ok else
                                            _('QuickBooks total %(qbo)s, Odoo total %(odoo)s', qbo=total,
                                              odoo=record.amount_total)})
            if ok:
                self.env['qbo.job'].search([('res_model', '=', 'account.move'), ('res_id', '=', record.id),
                                            ('state', '=', 'attention'), ('error_kind', '=', 'total_mismatch')]
                                           ).write({'state': 'done', 'done_at': fields.Datetime.now(),
                                                    'note': _('Tax taken from QuickBooks.')})
        else:
            self._set_line_taxes(connection, record, lines, flags, tax)
        record.message_post(body=_('US sales tax from QuickBooks: %(amount).2f (%(rate)s).', amount=total_tax,
                                   rate=tax.name if tax else _('no tax')))
        return total_tax

    def _order_items(self, order):
        return [{'kind': 'product' if not ln.display_type else 'note', 'quantity': ln.product_uom_qty,
                 'subtotal': ln.price_subtotal, 'line': ln} for ln in order.order_line.sorted('sequence')]

    def _line_text(self, item):
        """Odoo keeps no text on a product line unless someone typed one: fall back to the product name."""
        product = item.get('product')
        return item['name'] or (product.display_name if product else '') or ''

    def _description_line(self, text):
        return {'DetailType': 'DescriptionOnly', 'Description': (text or '')[:4000],
                'DescriptionLineDetail': {}}

    def _sales_lines(self, connection, document_lines, use_discount_line, tax_use='sale'):
        """document_lines: list of dicts with product, name, quantity, price_unit, subtotal, discount_amount,
        taxes, distribution, account, kind (product/note/section)."""
        lines = []
        discount_total = 0.0
        for item in document_lines:
            if item['kind'] != 'product':
                if item['name']:
                    lines.append(self._description_line(item['name']))
                continue
            qty = item['quantity'] or 0.0
            subtotal = money(item['subtotal'])
            if float_is_zero(qty, precision_digits=6):
                if float_is_zero(subtotal, precision_digits=2):
                    lines.append(self._description_line(item['name']))
                    continue
                qty = 1.0
            if use_discount_line and item['discount_amount']:
                unit = item['price_unit']
                amount = money(qty * unit)
                discount_total += amount - subtotal
            else:
                unit = subtotal / qty
                amount = subtotal
            detail = {'ItemRef': ref(self.ensure_item(connection, item['product'], item['account'])),
                      'Qty': qty, 'UnitPrice': float_round(unit, precision_digits=7),
                      'TaxCodeRef': ref(self._tax_code(connection, item['taxes'], tax_use))}
            if item.get('date'):
                detail['ServiceDate'] = fields.Date.to_string(item['date'])
            dims = self._dimensions(connection, item['distribution'])
            if 'ClassRef' in dims and connection.class_tracking == 'line':
                detail['ClassRef'] = dims['ClassRef']
            lines.append({'DetailType': 'SalesItemLineDetail', 'Amount': amount,
                          'Description': self._line_text(item)[:4000], 'SalesItemLineDetail': detail})
        if discount_total > 0.004:
            detail = {'PercentBased': False}
            if connection.discount_account_id.qbo_id:
                detail['DiscountAccountRef'] = ref(connection.discount_account_id.qbo_id)
            lines.append({'DetailType': 'DiscountLineDetail', 'Amount': money(discount_total),
                          'DiscountLineDetail': detail})
        return lines

    def _move_lines(self, move):
        out = []
        for line in move.invoice_line_ids.sorted('sequence'):
            kind = 'product' if line.display_type == 'product' else 'note'
            if line.display_type not in ('product', 'line_note', 'line_section', 'line_subsection'):
                continue
            discount_amount = line.quantity * line.price_unit - line.price_subtotal if line.discount else 0.0
            out.append({'kind': kind, 'product': line.product_id, 'name': line.name, 'quantity': line.quantity,
                        'price_unit': line.price_unit, 'subtotal': line.price_subtotal,
                        'discount_amount': discount_amount, 'taxes': self._lookup_taxes(line, line.tax_ids),
                        'line': line,
                        'distribution': line.analytic_distribution or {}, 'account': line.account_id})
        return out

    def _header_dims(self, connection, lines):
        distribution = next((ln['distribution'] for ln in lines if ln.get('distribution')), {})
        dims = self._dimensions(connection, distribution)
        out = {}
        if 'DepartmentRef' in dims:
            out['DepartmentRef'] = dims['DepartmentRef']
        if connection.class_tracking == 'txn' and 'ClassRef' in dims:
            out['ClassRef'] = dims['ClassRef']
        return out

    def _location_of_orders(self, connection, orders):
        """The QuickBooks location of the warehouse the sales orders ship from, when locations follow warehouses."""
        if connection.location_source != 'warehouse' or not connection.location_tracking:
            return None
        orders = orders.filtered(lambda o: 'warehouse_id' in o._fields and o.warehouse_id)
        location = self.env['qbo.warehouse.map'].location_for(connection, orders[:1].warehouse_id) if orders else False
        if not location and connection.default_location_id:
            location = connection.default_location_id.qbo_id
        return ref(location) if location else None

    def _existing_document(self, connection, client, entity, record, payload):
        """A QuickBooks document with the same number and contact that is linked to nothing in Odoo."""
        number = payload.get('DocNumber')
        if not connection.lookup_existing or not number or entity not in LOOKUP_ENTITIES:
            return None
        side = 'VendorRef' if entity in ('Bill', 'VendorCredit', 'PurchaseOrder') else 'CustomerRef'
        contact = (payload.get(side) or {}).get('value')
        Binding = self.env['qbo.binding']
        for row in client.find(entity, f"DocNumber = '{quote(number)}'"):
            if contact and (row.get(side) or {}).get('value') != contact:
                continue
            if Binding.search_count([('connection_id', '=', connection.id), ('qbo_type', '=', entity),
                                     ('qbo_id', '=', str(row['Id']))]):
                continue
            return row
        return None

    def _send_or_update(self, connection, client, entity, record, payload, request_key):
        """Create the QuickBooks document, or update it when it was sent before. Handles used numbers."""
        Binding = self.env['qbo.binding']
        binding = Binding.lookup(connection, record, entity)
        if binding:
            if binding.sent_hash == fingerprint(payload) and not self.env.context.get('qbo_force_out'):
                return None, binding
            payload = dict(payload, Id=binding.qbo_id, SyncToken=binding.sync_token)
            data = self._update(client, entity, payload, binding)
            return data, Binding.link(connection, record, entity, data, sent=payload)
        found = self._existing_document(connection, client, entity, record, payload)
        if found:
            # sent before (the link was lost) or entered by hand: link it and bring it up to date
            payload = dict(payload, Id=str(found['Id']), SyncToken=found.get('SyncToken', '0'))
            data = client.update(entity, payload)
            binding = Binding.link(connection, record, entity, data, sent=payload)
            record.message_post(body=_('Found %(entity)s %(number)s already in QuickBooks; linked and updated '
                                       'instead of made twice.', entity=entity, number=payload.get('DocNumber'))) \
                if hasattr(record, 'message_post') else None
            return data, binding
        attempt = 0
        while True:
            try:
                data = client.create(entity, payload, request_id=new_request_id(connection.id, entity, record._name,
                                                                                record.id, attempt))
                break
            except QboError as exc:
                if exc.kind != 'duplicate_number' or attempt >= 3:
                    raise
                attempt += 1
                policy = connection.duplicate_number
                if policy == 'stop':
                    raise JobError(_('QuickBooks already has %(entity)s number %(number)s.', entity=entity,
                                     number=payload.get('DocNumber')), 'duplicate_number') from exc
                number = payload.pop('DocNumber', None)
                if policy == 'suffix' and number:
                    payload['DocNumber'] = f'{number[:MAX_DOC_NUMBER - 3]}-{attempt}'
                elif number:
                    payload['PrivateNote'] = f"{_('Odoo number')} {number}. {payload.get('PrivateNote') or ''}"[:4000]
        return data, Binding.link(connection, record, entity, data, sent=payload)

    # ================================================================== invoices and bills
    def should_send_move(self, connection, move, forced=False):
        if move.move_type not in MOVE_ENTITY or move.state != 'posted':
            return False
        key = 'invoices' if move.is_sale_document(True) else 'bills'
        if not connection.direction_out(key):
            return False
        if move.company_id != connection.company_id:
            return False
        if self.env['qbo.binding'].lookup(connection, move, MOVE_ENTITY[move.move_type]).origin == 'qbo':
            return False
        journals = connection.sale_journal_ids if key == 'invoices' else connection.purchase_journal_ids
        if journals and move.journal_id not in journals:
            return False
        if not forced and connection.sync_from and (move.invoice_date or move.date) < connection.sync_from:
            return False
        return True

    # French overseas departments and regions, outside the EU VAT area
    FR_OVERSEAS = {'GP', 'MQ', 'GF', 'RE', 'YT', 'PM', 'BL', 'MF', 'WF', 'PF', 'NC', 'TF'}
    EU = {'AT', 'BE', 'BG', 'HR', 'CY', 'CZ', 'DK', 'EE', 'FI', 'DE', 'GR', 'HU', 'IE', 'IT', 'LV', 'LT', 'LU', 'MT',
          'NL', 'PL', 'PT', 'RO', 'SK', 'SI', 'ES', 'SE'}

    def _fr_location(self, connection, partner):
        """Where a sale or purchase of a QuickBooks France company takes place, from the contact country."""
        if connection.qbo_country != 'FR' or connection.fr_location != 'auto':
            return None
        code = partner.country_id.code or 'FR'
        if code == 'FR':
            return 'WithinFrance'
        if code in self.FR_OVERSEAS:
            return 'FranceOverseas'
        return 'OutsideFranceWithEU' if code in self.EU else 'OutsideEU'

    def _move_payload(self, connection, move):
        entity = MOVE_ENTITY[move.move_type]
        sale = entity in ('Invoice', 'CreditMemo')
        partner = move.commercial_partner_id
        currency = connection.qbo_currency(move.currency_id)
        side = 'Customer' if sale else 'Vendor'
        partner_id = self.ensure_partner(connection, partner, side, currency)
        day = connection.open_date(move.invoice_date or move.date)
        if day is None:
            raise JobError(_('The books are closed in QuickBooks until %s.', connection.books_closed_until),
                           'closed_period')
        lines = self._move_lines(move)
        payload = {('CustomerRef' if sale else 'VendorRef'): ref(partner_id), 'TxnDate': fields.Date.to_string(day)}
        location = self._fr_location(connection, partner)
        if location:
            payload['TransactionLocationType'] = location
        number = self._doc_number(connection, move.name if sale else (move.ref or move.name))
        if number:
            payload['DocNumber'] = number
        if move.invoice_date_due and entity in ('Invoice', 'Bill'):
            payload['DueDate'] = fields.Date.to_string(max(move.invoice_date_due, day))
        term = self.env['qbo.term.map'].for_term(connection, move.invoice_payment_term_id)
        if term and entity in ('Invoice', 'Bill'):
            payload['SalesTermRef'] = ref(term)
        if currency:
            payload['CurrencyRef'] = ref(currency)
            rate = self._rate(move, move.amount_total, move.amount_total_signed)
            if rate:
                payload['ExchangeRate'] = float_round(rate, precision_digits=6)
        note = [move.name]
        if move.ref and move.ref != number:
            note.append(move.ref)
        payload['PrivateNote'] = ' / '.join(n for n in note if n)[:4000]
        payload.update(self._header_dims(connection, lines))
        mode = connection.effective_tax_mode()
        if sale:
            payload['Line'] = self._sales_lines(connection, lines, connection.discount_mode == 'line', 'sale')
            if move.partner_id.email:
                payload['BillEmail'] = {'Address': move.partner_id.email.split(',')[0].strip()[:100]}
            billing = self._address(move.partner_id)
            if billing:
                payload['BillAddr'] = billing
            shipping = self._address(move.partner_shipping_id) if 'partner_shipping_id' in move._fields and \
                move.partner_shipping_id and move.partner_shipping_id != move.partner_id else None
            if shipping:
                payload['ShipAddr'] = shipping
            if move.narration:
                from odoo.tools import html2plaintext
                payload['CustomerMemo'] = {'value': html2plaintext(move.narration)[:1000]}
            if entity == 'Invoice':
                if connection.online_card:
                    payload['AllowOnlineCreditCardPayment'] = True
                if connection.online_bank:
                    payload['AllowOnlineACHPayment'] = True
            location = self._location_of_orders(connection, move.invoice_line_ids.sale_line_ids.order_id)
            if location:
                payload['DepartmentRef'] = location
        else:
            payload['Line'] = self._bill_lines(connection, move, lines)
        if mode == 'line':
            payload['GlobalTaxCalculation'] = 'TaxExcluded' if move.amount_tax or move.invoice_line_ids.tax_ids \
                else 'NotApplicable'
        if sale or mode == 'line':
            detail = self._txn_tax_detail(connection, move, 'sale' if sale else 'purchase')
            if detail is not None:
                payload['TxnTaxDetail'] = detail
        self.env['qbo.field.map'].apply_out(connection, 'invoice' if sale else 'bill', move, payload)
        return entity, payload

    def _bill_lines(self, connection, move, lines):
        Accounts = self.env['qbo.account.map']
        mode = connection.effective_tax_mode()
        out = []
        for item in lines:
            if item['kind'] != 'product':
                continue
            amount = money(item['subtotal'])
            if float_is_zero(amount, precision_digits=2):
                continue
            dims = self._dimensions(connection, item['distribution'])
            product = item['product']
            use_item = product and connection.item_mode == 'product' and self._item_type(connection, product) == \
                'Inventory'
            if use_item:
                qty = item['quantity'] or 1.0
                detail = {'ItemRef': ref(self.ensure_item(connection, product)), 'Qty': qty,
                          'UnitPrice': float_round(amount / qty, precision_digits=7)}
                line = {'DetailType': 'ItemBasedExpenseLineDetail', 'Amount': amount,
                        'Description': self._line_text(item)[:4000], 'ItemBasedExpenseLineDetail': detail}
            else:
                detail = {'AccountRef': ref(Accounts.for_account(connection, item['account']))}
                line = {'DetailType': 'AccountBasedExpenseLineDetail', 'Amount': amount,
                        'Description': self._line_text(item)[:4000], 'AccountBasedExpenseLineDetail': detail}
            if mode == 'line':
                detail['TaxCodeRef'] = ref(self._tax_code(connection, item['taxes'], 'purchase'))
            if 'ClassRef' in dims and connection.class_tracking == 'line':
                detail['ClassRef'] = dims['ClassRef']
            out.append(line)
        if mode in ('ast', 'us_code') and connection.us_bill_tax == 'line' and move.amount_tax:
            for tax, (amount, _base) in self._tax_totals(move).items():
                if float_is_zero(amount, precision_digits=2):
                    continue
                account = connection.us_bill_tax_account_id.qbo_id
                if not account:
                    rep = tax.invoice_repartition_line_ids.filtered(lambda r: r.repartition_type == 'tax')[:1]
                    if rep.account_id:
                        account = Accounts.for_account(connection, rep.account_id)
                if not account:
                    raise JobError(_('Set the account for US bill tax on the QuickBooks company, or map the account '
                                     'of the tax %s.', tax.name), 'not_mapped')
                out.append({'DetailType': 'AccountBasedExpenseLineDetail', 'Amount': money(abs(amount)),
                            'Description': tax.name,
                            'AccountBasedExpenseLineDetail': {'AccountRef': ref(account)}})
        return out

    def _job_move(self, job):
        connection = job.connection_id
        move = job.record()
        if not move:
            return _('Document removed.')
        forced = bool((job.payload_data() or {}).get('forced')) or self.env.context.get('qbo_force_out')
        if not self.should_send_move(connection, move, forced=forced):
            return _('Not sent: the document is not posted, or the options of the QuickBooks company leave it out.')
        client = connection._client()
        entity, payload = self._move_payload(connection, move)
        data, binding = self._send_or_update(connection, client, entity, move, payload, move.name)
        move.with_context(qbo_syncing=True).write({'qbo_state': 'sent', 'qbo_error': False})
        if data is None:
            return _('Unchanged, nothing sent.')
        notes = [_('%(entity)s %(id)s', entity=entity, id=data.get('Id'))]
        if connection.dir_attachments:
            notes.append(self._attach(connection, client, move, entity, data['Id']))
        if entity == 'Invoice':
            if connection.send_email and move.partner_id.email:
                try:
                    client.send('Invoice', data['Id'], move.partner_id.email.split(',')[0].strip())
                    notes.append(_('emailed from QuickBooks'))
                except QboError as exc:
                    notes.append(_('not emailed: %s', exc))
            if connection.fetch_pay_link:
                try:
                    full = client.read('Invoice', data['Id'], params={'include': 'invoiceLink'})
                    if full.get('InvoiceLink'):
                        binding.pay_link = full['InvoiceLink']
                except QboError as exc:
                    _logger.info('QuickBooks payment link not read: %s', exc)
        total = float(data.get('TotalAmt') or 0.0)
        if abs(total - move.amount_total) > (connection.total_tolerance or 0.0) + 0.0001:
            move.with_context(qbo_syncing=True).write({
                'qbo_state': 'mismatch',
                'qbo_error': _('QuickBooks total %(qbo)s, Odoo total %(odoo)s', qbo=total, odoo=move.amount_total)})
            return NeedsAttention(_('%(entity)s sent, but QuickBooks totals %(qbo).2f and Odoo %(odoo).2f.',
                                    entity=entity, qbo=total, odoo=move.amount_total), 'total_mismatch')
        return ', '.join(n for n in notes if n)

    def _attach(self, connection, client, move, entity, qbo_id):
        try:
            if entity in ('Invoice', 'CreditMemo'):
                if self.env.context.get('qbo_no_pdf'):
                    return None
                content, _kind = self.env['ir.actions.report']._render_qweb_pdf('account.account_invoices', move.ids)
                filename = f"{(move.name or 'invoice').replace('/', '-')}.pdf"
                mimetype = 'application/pdf'
            else:
                attachment = move.message_main_attachment_id or self.env['ir.attachment'].search(
                    [('res_model', '=', 'account.move'), ('res_id', '=', move.id)], limit=1)
                if not attachment:
                    return None
                content = attachment.raw or b''
                filename, mimetype = attachment.name, attachment.mimetype or 'application/octet-stream'
            client.upload(filename, mimetype, content, entity=entity, entity_id=qbo_id)
            return _('file attached')
        except Exception as exc:  # the document itself is in QuickBooks; a missing file is only noted
            _logger.info('QuickBooks attachment of %s failed: %s', move.name, exc)
            return _('file not attached: %s', exc)

    # ================================================================== payments
    def should_send_payment(self, connection, payment):
        if payment.state not in ('paid', 'reconciled', 'in_process') or payment.company_id != connection.company_id:
            return False
        key = 'payments' if payment.partner_type == 'customer' else 'bill_payments'
        if not connection.direction_out(key):
            return False
        entity = 'Payment' if payment.partner_type == 'customer' else 'BillPayment'
        if self.env['qbo.binding'].lookup(connection, payment, entity).origin == 'qbo':
            return False
        return not connection.sync_from or payment.date >= connection.sync_from

    def _payment_allocations(self, payment):
        """[(invoice, amount in payment currency)] for the invoices or bills the payment settles."""
        invoices = (payment.reconciled_invoice_ids | payment.reconciled_bill_ids).filtered(
            lambda m: m.move_type in MOVE_ENTITY)
        out = defaultdict(float)
        if payment.move_id:
            counterpart = payment.move_id.line_ids.filtered(
                lambda ln: ln.account_id.account_type in ('asset_receivable', 'liability_payable'))
            for line in counterpart:
                for partial in line.matched_debit_ids | line.matched_credit_ids:
                    other = partial.debit_move_id if partial.credit_move_id == line else partial.credit_move_id
                    if other.move_id in invoices:
                        if payment.currency_id == payment.company_id.currency_id:
                            amount = partial.amount
                        else:
                            amount = partial.debit_amount_currency if partial.debit_move_id == line else \
                                partial.credit_amount_currency
                        out[other.move_id] += amount
        if not out and invoices:
            left = payment.amount
            for invoice in invoices.sorted(lambda m: (m.invoice_date or m.date, m.id)):
                share = min(left, invoice.amount_total)
                if share > 0:
                    out[invoice] += share
                    left -= share
        return [(inv, money(amount)) for inv, amount in out.items() if amount > 0.004]

    def _deposit_account(self, connection, journal):
        qbo_id = None
        if journal.default_account_id:
            qbo_id = self.env['qbo.account.map'].for_account(connection, journal.default_account_id, required=False)
        qbo_id = qbo_id or connection.payment_account_id.qbo_id
        if not qbo_id:
            raise JobError(_('The journal %s is not mapped: map its bank account to a QuickBooks account, or set '
                             '"Deposit to when the journal is not mapped" on the QuickBooks company.', journal.name),
                           'not_mapped')
        return qbo_id

    def _payment_payload(self, connection, payment):
        customer = payment.partner_type == 'customer'
        if (customer and payment.payment_type == 'outbound') or (not customer and payment.payment_type == 'inbound'):
            return None, None
        entity = 'Payment' if customer else 'BillPayment'
        currency = connection.qbo_currency(payment.currency_id)
        partner_id = self.ensure_partner(connection, payment.partner_id, 'Customer' if customer else 'Vendor',
                                         currency)
        day = connection.open_date(payment.date)
        if day is None:
            raise JobError(_('The books are closed in QuickBooks until %s.', connection.books_closed_until),
                           'closed_period')
        lines = []
        Binding = self.env['qbo.binding']
        for invoice, amount in self._payment_allocations(payment):
            inv_entity = MOVE_ENTITY[invoice.move_type]
            binding = Binding.lookup(connection, invoice, inv_entity)
            if not binding:
                if self.should_send_move(connection, invoice, forced=True):
                    raise JobError(_('%s is not in QuickBooks yet; it was queued and the payment follows.',
                                     invoice.name), 'linked_missing', retry=True,
                                   then=[('invoice' if customer else 'bill', invoice)])
                continue
            if inv_entity in ('CreditMemo', 'VendorCredit'):
                continue
            lines.append({'Amount': amount, 'LinkedTxn': [{'TxnId': binding.qbo_id, 'TxnType': inv_entity}]})
        total = money(payment.amount)
        account = self._deposit_account(connection, payment.journal_id)
        reference = clip(payment.memo or payment.name, MAX_DOC_NUMBER)
        payload = {('CustomerRef' if customer else 'VendorRef'): ref(partner_id), 'TotalAmt': total,
                   'TxnDate': fields.Date.to_string(day), 'Line': lines,
                   'PrivateNote': (payment.name or '')[:4000]}
        if currency:
            payload['CurrencyRef'] = ref(currency)
            if payment.move_id and payment.amount:
                rate = self._rate(payment, payment.amount, abs(payment.move_id.amount_total_signed))
                if rate:
                    payload['ExchangeRate'] = float_round(rate, precision_digits=6)
        method = self.env['qbo.paymethod.map'].search([('connection_id', '=', connection.id),
                                                       ('journal_id', '=', payment.journal_id.id)], limit=1)
        if customer:
            payload['DepositToAccountRef'] = ref(account)
            if reference:
                payload['PaymentRefNum'] = reference
            if method:
                payload['PaymentMethodRef'] = ref(method.qbo_id)
        else:
            card = payment.journal_id.type == 'credit' or (
                payment.journal_id.default_account_id.account_type == 'liability_credit_card')
            pay_type = 'CreditCard' if card else connection.bill_payment_type
            payload['PayType'] = pay_type
            if pay_type == 'CreditCard':
                payload['CreditCardPayment'] = {'CCAccountRef': ref(account)}
            else:
                payload['CheckPayment'] = {'BankAccountRef': ref(account)}
            if reference:
                payload['DocNumber'] = reference
        return entity, payload

    def _job_payment(self, job):
        connection = job.connection_id
        payment = job.record()
        if not payment:
            return _('Payment removed.')
        if not self.should_send_payment(connection, payment) and not self.env.context.get('qbo_force_out'):
            return _('Not sent: the options of the QuickBooks company leave this payment out.')
        entity, payload = self._payment_payload(connection, payment)
        if entity is None:
            return NeedsAttention(_('Refunds paid to customers, and refunds received from vendors, are recorded in '
                                    'QuickBooks by hand (refund receipt or deposit).'), 'held')
        client = connection._client()
        data, _binding = self._send_or_update(connection, client, entity, payment, payload, payment.name)
        payment.with_context(qbo_syncing=True).write({'qbo_state': 'sent', 'qbo_error': False})
        if data is None:
            return _('Unchanged, nothing sent.')
        return _('%(entity)s %(id)s', entity=entity, id=data.get('Id'))

    # ================================================================== credit notes applied to invoices
    def _job_credit_apply(self, job):
        connection = job.connection_id
        partial = job.record()
        if not partial:
            return _('The matching was undone.')
        debit, credit = partial.debit_move_id.move_id, partial.credit_move_id.move_id
        invoice = (debit | credit).filtered(lambda m: m.move_type in ('out_invoice', 'in_invoice'))
        credit_note = (debit | credit).filtered(lambda m: m.move_type in ('out_refund', 'in_refund'))
        if len(invoice) != 1 or len(credit_note) != 1:
            return _('Not an invoice matched with a credit note.')
        Binding = self.env['qbo.binding']
        inv_entity, cn_entity = MOVE_ENTITY[invoice.move_type], MOVE_ENTITY[credit_note.move_type]
        inv_b, cn_b = Binding.lookup(connection, invoice, inv_entity), Binding.lookup(
            connection, credit_note, cn_entity)
        if not (inv_b and cn_b):
            raise JobError(_('The invoice and the credit note must both be in QuickBooks first.'), 'linked_missing',
                           retry=True)
        customer = invoice.move_type == 'out_invoice'
        amount = money(partial.debit_amount_currency if invoice.currency_id != invoice.company_id.currency_id
                       else partial.amount)
        partner_id = self.ensure_partner(connection, invoice.commercial_partner_id,
                                         'Customer' if customer else 'Vendor',
                                         connection.qbo_currency(invoice.currency_id))
        lines = [{'Amount': amount, 'LinkedTxn': [{'TxnId': inv_b.qbo_id, 'TxnType': inv_entity}]},
                 {'Amount': amount, 'LinkedTxn': [{'TxnId': cn_b.qbo_id, 'TxnType': cn_entity}]}]
        day = connection.open_date(max(invoice.date, credit_note.date)) or fields.Date.context_today(self)
        if customer:
            entity = 'Payment'
            payload = {'CustomerRef': ref(partner_id), 'TotalAmt': 0, 'TxnDate': fields.Date.to_string(day),
                       'Line': lines}
        else:
            entity = 'BillPayment'
            payload = {'VendorRef': ref(partner_id), 'TotalAmt': 0, 'TxnDate': fields.Date.to_string(day),
                       'PayType': 'Check', 'Line': lines,
                       'CheckPayment': {'BankAccountRef': ref(self._deposit_account(
                           connection, self.env['account.journal'].search(
                               [('type', '=', 'bank'), ('company_id', '=', connection.company_id.id)], limit=1)))}}
        currency = connection.qbo_currency(invoice.currency_id)
        if currency:
            payload['CurrencyRef'] = ref(currency)
        client = connection._client()
        data, _binding = self._send_or_update(connection, client, entity, partial, payload, partial.id)
        return _('Credit applied (%(entity)s %(id)s)', entity=entity, id=(data or {}).get('Id'))

    # ================================================================== journal entries
    def should_send_entry(self, connection, move):
        if move.move_type != 'entry' or move.state != 'posted' or move.company_id != connection.company_id:
            return False
        if not connection.direction_out('entries') or move.journal_id not in connection.entry_journal_ids:
            return False
        if move.origin_payment_id and connection.direction_out('payments' if move.origin_payment_id.partner_type ==
                                                               'customer' else 'bill_payments'):
            return False
        if self.env['qbo.binding'].lookup(connection, move, 'JournalEntry').origin == 'qbo':
            return False
        return not connection.sync_from or move.date >= connection.sync_from

    def _entity_for_line(self, connection, line, currency):
        if line.account_id.account_type not in ('asset_receivable', 'liability_payable') or not line.partner_id:
            return None
        side = 'Customer' if line.account_id.account_type == 'asset_receivable' else 'Vendor'
        return {'Type': side, 'EntityRef': ref(self.ensure_partner(connection, line.partner_id, side, currency))}

    def _entry_line(self, connection, account, amount, description, distribution=None, entity=None):
        detail = {'PostingType': 'Debit' if amount > 0 else 'Credit',
                  'AccountRef': ref(self.env['qbo.account.map'].for_account(connection, account))}
        detail.update(self._dimensions(connection, distribution or {}))
        if entity:
            detail['Entity'] = entity
        return {'DetailType': 'JournalEntryLineDetail', 'Amount': money(abs(amount)),
                'Description': (description or '')[:4000], 'JournalEntryLineDetail': detail}

    def _job_entry(self, job):
        connection = job.connection_id
        move = job.record()
        if not move:
            return _('Entry removed.')
        if not self.should_send_entry(connection, move) and not self.env.context.get('qbo_force_out'):
            return _('Not sent: the options of the QuickBooks company leave this entry out.')
        currency = connection.qbo_currency(move.currency_id)
        day = connection.open_date(move.date)
        if day is None:
            raise JobError(_('The books are closed in QuickBooks until %s.', connection.books_closed_until),
                           'closed_period')
        lines = []
        for line in move.line_ids:
            amount = line.amount_currency if currency else line.balance
            if float_is_zero(amount, precision_digits=2):
                continue
            lines.append(self._entry_line(connection, line.account_id, amount, line.name or move.ref,
                                          line.analytic_distribution, self._entity_for_line(connection, line, currency)))
        if not lines:
            return _('Nothing to send: every line is zero.')
        payload = {'TxnDate': fields.Date.to_string(day), 'Line': lines,
                   'PrivateNote': ' / '.join(p for p in [move.name, move.ref] if p)[:4000]}
        number = self._doc_number(connection, move.name)
        if number:
            payload['DocNumber'] = number
        if currency:
            payload['CurrencyRef'] = ref(currency)
            rate = self._rate(move, sum(abs(ln.amount_currency) for ln in move.line_ids),
                              sum(abs(ln.balance) for ln in move.line_ids))
            if rate:
                payload['ExchangeRate'] = float_round(rate, precision_digits=6)
        data, _binding = self._send_or_update(connection, connection._client(), 'JournalEntry', move, payload,
                                              move.name)
        move.with_context(qbo_syncing=True).write({'qbo_state': 'sent', 'qbo_error': False})
        return _('Journal entry %s', (data or {}).get('Id')) if data else _('Unchanged, nothing sent.')

    def _job_entry_summary(self, job):
        summary = job.record()
        if not summary:
            return _('Summary removed.')
        connection = job.connection_id
        grouped = defaultdict(float)
        dims_of = {}
        for line in summary.move_ids.line_ids:
            if float_is_zero(line.balance, precision_digits=2):
                continue
            partner = line.partner_id.commercial_partner_id if line.account_id.account_type in (
                'asset_receivable', 'liability_payable') else self.env['res.partner']
            dims = self._dimensions(connection, line.analytic_distribution or {})
            dims_key = tuple(sorted((k, v['value']) for k, v in dims.items()))
            key = (line.account_id.id, partner.id, dims_key, 'D' if line.balance > 0 else 'C')
            grouped[key] += line.balance
            dims_of[key] = dims
        lines = []
        for key, amount in sorted(grouped.items(), key=lambda kv: (kv[0][0], kv[0][1], kv[0][2], kv[0][3])):
            account = self.env['account.account'].browse(key[0])
            entity = None
            if key[1]:
                side = 'Customer' if account.account_type == 'asset_receivable' else 'Vendor'
                entity = {'Type': side, 'EntityRef': ref(self.ensure_partner(
                    connection, self.env['res.partner'].browse(key[1]), side))}
            line = self._entry_line(connection, account, amount, summary.name, None, entity)
            line['JournalEntryLineDetail'].update(dims_of[key])
            lines.append(line)
        if not lines:
            summary.state = 'sent'
            return _('Nothing to send.')
        day = connection.open_date(summary.date_to)
        if day is None:
            raise JobError(_('The books are closed in QuickBooks until %s.', connection.books_closed_until),
                           'closed_period')
        payload = {'TxnDate': fields.Date.to_string(day), 'Line': lines, 'PrivateNote': summary.name[:4000]}
        data, binding = self._send_or_update(connection, connection._client(), 'JournalEntry', summary, payload,
                                             summary.name)
        summary.write({'state': 'sent', 'qbo_id': binding.qbo_id})
        return _('Summary sent as journal entry %s', binding.qbo_id)

    # ================================================================== estimates and purchase orders
    def _job_order(self, job):
        connection = job.connection_id
        order = job.record()
        if not order:
            return _('Order removed.')
        client = connection._client()
        if job.kind == 'estimate':
            entity = 'Estimate'
            if order.state == 'cancel':
                return self._cancel_binding(connection, client, order, entity)
            currency = connection.qbo_currency(order.currency_id)
            lines = []
            for line in order.order_line.sorted('sequence'):
                kind = 'product' if not line.display_type else 'note'
                lines.append({'kind': kind, 'product': line.product_id, 'name': line.name, 'line': line,
                              'quantity': line.product_uom_qty, 'price_unit': line.price_unit,
                              'subtotal': line.price_subtotal, 'taxes': self._lookup_taxes(line, line.tax_ids),
                              'discount_amount': line.product_uom_qty * line.price_unit - line.price_subtotal
                              if line.discount else 0.0, 'distribution': line.analytic_distribution or {},
                              'account': line.product_id.product_tmpl_id.get_product_accounts().get('income')
                              if line.product_id else None})
            payload = {'CustomerRef': ref(self.ensure_partner(connection, order.partner_id, 'Customer', currency)),
                       'TxnDate': fields.Date.to_string(fields.Date.to_date(order.date_order)),
                       'Line': self._sales_lines(connection, lines, connection.discount_mode == 'line', 'sale'),
                       'PrivateNote': order.name}
            payload.update(self._header_dims(connection, lines))
            location = self._location_of_orders(connection, order)
            if location:
                payload['DepartmentRef'] = location
            if order.validity_date:
                payload['ExpirationDate'] = fields.Date.to_string(order.validity_date)
            if order.state == 'sale':
                payload['TxnStatus'] = 'Accepted'
            if connection.effective_tax_mode() == 'line':
                payload['GlobalTaxCalculation'] = 'TaxExcluded'
            elif connection.send_tax_amount and not self.env.context.get('qbo_tax_lookup'):
                payload['TxnTaxDetail'] = {'TotalTax': money(order.amount_tax)}
        else:
            entity = 'PurchaseOrder'
            if order.state == 'cancel':
                return self._cancel_binding(connection, client, order, entity)
            currency = connection.qbo_currency(order.currency_id)
            lines = []
            Accounts = self.env['qbo.account.map']
            for line in order.order_line.filtered(lambda ln: not ln.display_type):
                if line.product_id and connection.item_mode == 'product':
                    detail = {'ItemRef': ref(self.ensure_item(connection, line.product_id)),
                              'Qty': line.product_qty, 'UnitPrice': line.price_unit}
                    lines.append({'DetailType': 'ItemBasedExpenseLineDetail', 'Amount': money(line.price_subtotal),
                                  'Description': (line.name or '')[:4000], 'ItemBasedExpenseLineDetail': detail})
                else:
                    expense = line.product_id.product_tmpl_id.get_product_accounts().get('expense') \
                        if line.product_id else None
                    if not expense:
                        continue
                    lines.append({'DetailType': 'AccountBasedExpenseLineDetail',
                                  'Amount': money(line.price_subtotal), 'Description': (line.name or '')[:4000],
                                  'AccountBasedExpenseLineDetail': {
                                      'AccountRef': ref(Accounts.for_account(connection, expense))}})
            payable = Accounts.search([('connection_id', '=', connection.id), ('account_type', '=', 'Accounts Payable'),
                                       ('active_in_qbo', '=', True)], limit=1)
            payload = {'VendorRef': ref(self.ensure_partner(connection, order.partner_id, 'Vendor', currency)),
                       'TxnDate': fields.Date.to_string(fields.Date.to_date(order.date_approve or order.date_order)),
                       'Line': lines, 'PrivateNote': order.name}
            if payable:
                payload['APAccountRef'] = ref(payable.qbo_id)
        number = self._doc_number(connection, order.name)
        if number:
            payload['DocNumber'] = number
        if currency:
            payload['CurrencyRef'] = ref(currency)
        data, _binding = self._send_or_update(connection, client, entity, order, payload, order.name)
        return _('%(entity)s %(id)s', entity=entity, id=data.get('Id')) if data else _('Unchanged, nothing sent.')

    # ================================================================== stock
    def _job_stock(self, job):
        connection = job.connection_id
        move = job.record()
        if not move or move.state != 'done':
            return _('Stock move not done.')
        product = move.product_id
        if self._item_type(connection, product) != 'Inventory':
            return _('The product is not an inventory item in QuickBooks.')
        if not connection.stock_adjust_account_id.qbo_id:
            raise JobError(_('Set the inventory adjustment account on the QuickBooks company.'), 'config')
        sign = 1 if move.location_dest_id.usage == 'internal' else -1
        qty = move.uom_id._compute_quantity(move.quantity, product.uom_id) * sign
        payload = {'AdjustAccountRef': ref(connection.stock_adjust_account_id.qbo_id),
                   'TxnDate': fields.Date.to_string(fields.Date.to_date(move.date)),
                   'PrivateNote': (move.reference or move.name or '')[:4000],
                   'Line': [{'DetailType': 'ItemAdjustmentLineDetail',
                             'ItemAdjustmentLineDetail': {'ItemRef': ref(self.ensure_item(connection, product)),
                                                          'QtyDiff': qty}}]}
        data, _binding = self._send_or_update(connection, connection._client(), 'InventoryAdjustment', move, payload,
                                              move.id)
        return _('Inventory adjustment %s', (data or {}).get('Id'))

    # ================================================================== voids and deletes
    def _cancel_binding(self, connection, client, record, entity):
        binding = self.env['qbo.binding'].lookup(connection, record, entity)
        if not binding or binding.voided:
            return _('Nothing in QuickBooks to cancel.')
        policy = connection.cancel_policy
        if policy == 'flag':
            return NeedsAttention(_('%(name)s was cancelled in Odoo; it is still in QuickBooks as %(entity)s '
                                    '%(id)s.', name=record.display_name, entity=entity, id=binding.qbo_id), 'held')
        current = client.read(entity, binding.qbo_id)
        if not current:
            binding.voided = True
            return _('Already gone from QuickBooks.')
        can_void = entity in ('Invoice', 'Payment', 'SalesReceipt', 'BillPayment')
        if policy == 'void' and can_void:
            client.void(entity, binding.qbo_id, current.get('SyncToken'))
            done = _('voided')
        else:
            client.delete(entity, binding.qbo_id, current.get('SyncToken'))
            done = _('deleted')
        binding.voided = True
        return _('%(entity)s %(id)s %(done)s in QuickBooks', entity=entity, id=binding.qbo_id, done=done)

    def _job_cancel(self, job):
        record = job.record()
        if not record:
            return _('Record removed.')
        entity = (job.payload_data() or {}).get('entity') or job.qbo_type
        return self._cancel_binding(job.connection_id, job.connection_id._client(), record, entity)

    # ================================================================== queue helpers
    @api.model
    def queue_record(self, connection, record, forced=False, topic='button'):
        """Queue whatever this record needs to reach QuickBooks."""
        Job = self.env['qbo.job']
        payload = {'forced': True} if forced else None
        if record._name == 'account.move':
            if record.move_type in MOVE_ENTITY:
                kind = 'invoice' if record.is_sale_document(True) else 'bill'
                return Job.enqueue(connection, kind, record, payload=payload, topic=topic)
            return Job.enqueue(connection, 'entry', record, payload=payload, topic=topic)
        if record._name == 'account.payment':
            kind = 'payment' if record.partner_type == 'customer' else 'bill_payment'
            return Job.enqueue(connection, kind, record, topic=topic)
        if record._name == 'res.partner':
            jobs = Job.browse()
            if connection.direction_out('customers') and (record.customer_rank or not record.supplier_rank):
                jobs |= Job.enqueue(connection, 'customer', record, topic=topic)
            if connection.direction_out('vendors') and record.supplier_rank:
                jobs |= Job.enqueue(connection, 'vendor', record, topic=topic)
            return jobs
        if record._name == 'product.product':
            return Job.enqueue(connection, 'item', record, topic=topic)
        if record._name == 'sale.order':
            return Job.enqueue(connection, 'estimate', record, topic=topic)
        if record._name == 'purchase.order':
            return Job.enqueue(connection, 'purchase_order', record, topic=topic)
        return Job.browse()

    @api.model
    @tracked('send')
    def _cron_send(self):
        """Safety net for automatic sending: posted documents and payments with no link and no job."""
        for connection in self.env['qbo.connection'].search([('state', '=', 'connected'), ('sync_active', '=', True),
                                                             ('export_trigger', '=', 'auto')]):
            company = connection.company_id
            linked = self.env['qbo.binding'].search([('connection_id', '=', connection.id),
                                                     ('res_model', 'in', ('account.move', 'account.payment'))])
            linked_ids = defaultdict(set)
            for binding in linked:
                linked_ids[binding.res_model].add(binding.res_id)
            queued = self.env['qbo.job'].search([('connection_id', '=', connection.id),
                                                 ('res_model', 'in', ('account.move', 'account.payment')),
                                                 ('state', 'in', ('pending', 'attention', 'running'))])
            for job in queued:
                linked_ids[job.res_model].add(job.res_id)
            domain = [('company_id', '=', company.id), ('state', '=', 'posted')]
            if connection.sync_from:
                domain.append(('date', '>=', connection.sync_from))
            moves = self.env['account.move'].search(domain + [('id', 'not in', list(linked_ids['account.move']))],
                                                    limit=500)
            for move in moves:
                if self.should_send_move(connection, move) or (connection.entry_mode == 'entry' and
                                                               self.should_send_entry(connection, move)):
                    self.queue_record(connection, move, topic='schedule')
            payments = self.env['account.payment'].search(
                [('company_id', '=', company.id), ('state', 'in', ('paid', 'reconciled', 'in_process')),
                 ('id', 'not in', list(linked_ids['account.payment']))] +
                ([('date', '>=', connection.sync_from)] if connection.sync_from else []), limit=500)
            for payment in payments:
                if self.should_send_payment(connection, payment):
                    self.queue_record(connection, payment, topic='schedule')
        self.env['qbo.job']._trigger_worker()
