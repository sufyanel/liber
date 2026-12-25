"""QuickBooks to Odoo: contacts, items, invoices, bills, credit notes, payments, journal entries, sales
receipts, expenses and deposits, plus the change check (CDC) that feeds the queue."""
import logging
from datetime import timedelta

from odoo import _, api, fields, models
from odoo.tools import float_compare, float_is_zero

from .qbo_extra import tracked
from ..lib.client import QboError
from ..lib.countries import to_alpha2
from .qbo_connection import to_date
from .qbo_job import JobError, NeedsAttention

_logger = logging.getLogger(__name__)

# QuickBooks entity -> direction key on the QuickBooks company
ENTITY_DIRECTION = {
    'Customer': 'customers', 'Vendor': 'vendors', 'Item': 'products', 'Invoice': 'invoices', 'CreditMemo': 'invoices',
    'Bill': 'bills', 'VendorCredit': 'bills', 'Payment': 'payments', 'BillPayment': 'bill_payments',
    'JournalEntry': 'entries', 'SalesReceipt': 'sales_receipts', 'RefundReceipt': 'sales_receipts',
    'Purchase': 'expenses', 'Deposit': 'expenses', 'Transfer': 'expenses',
}
LIST_ENTITIES = {'Account': 'qbo.account.map', 'TaxCode': 'qbo.tax.map', 'Term': 'qbo.term.map',
                 'PaymentMethod': 'qbo.paymethod.map', 'Class': 'qbo.dimension.map', 'Department': 'qbo.dimension.map'}
MOVE_TYPES = {'Invoice': 'out_invoice', 'CreditMemo': 'out_refund', 'Bill': 'in_invoice', 'VendorCredit': 'in_refund',
              'SalesReceipt': 'out_invoice', 'RefundReceipt': 'out_refund'}
# the spelling QuickBooks uses in webhooks is lower case
ENTITY_NAMES = {name.lower(): name for name in list(ENTITY_DIRECTION) + list(LIST_ENTITIES) + ['Estimate',
                                                                                               'PurchaseOrder']}


def num(value):
    try:
        return float(value or 0.0)
    except (TypeError, ValueError):
        return 0.0


def ref_id(value):
    return str((value or {}).get('value') or '') or None


class QboImport(models.AbstractModel):
    _name = 'qbo.import'
    _description = 'QuickBooks reading'

    # ================================================================== queue entry
    def _job_pull(self, job):
        connection = job.connection_id
        entity = ENTITY_NAMES.get((job.qbo_type or '').lower(), job.qbo_type)
        operation = (job.operation or '').lower()
        payload = job.payload_data() or {}
        if operation in ('deleted', 'delete', 'void'):
            result = self.apply_removed(connection, entity, job.qbo_id, operation)
        else:
            data = payload.get('data')
            if not data:
                try:
                    data = connection._client().read(entity, job.qbo_id)
                except QboError as exc:
                    if exc.kind != 'not_found':
                        raise
                    data = {'status': 'Deleted'}
            if data.get('status') == 'Deleted':
                result = self.apply_removed(connection, entity, job.qbo_id, 'deleted')
            else:
                result = self.apply_record(connection, entity, data, force=bool(payload.get('force_in')),
                                           bulk=bool(payload.get('bulk')))
        if isinstance(result, tuple):
            record, note = result
            if record:
                job.link_record(record)
            return note
        return result

    def apply_record(self, connection, entity, data, force=False, bulk=False):
        """Bring one QuickBooks record into Odoo. Returns (record, note) or a note.

        force: a person chose the QuickBooks version of a contact or product (conflicts, Read again).
        bulk: the import tool, which reads whatever its options say, whatever the directions and dates.
        Neither ever rewrites an invoice, bill, payment or entry that Odoo itself sent."""
        if entity in LIST_ENTITIES:
            return self._apply_list(connection, entity, data)
        key = ENTITY_DIRECTION.get(entity)
        if not key:
            return _('%s is not read by the connector.', entity)
        binding = self.env['qbo.binding'].search([('connection_id', '=', connection.id),
                                                  ('qbo_type', '=like', f'{entity}%'),
                                                  ('qbo_id', '=', str(data.get('Id')))], limit=1)
        own_master = entity in ('Customer', 'Vendor', 'Item')
        if binding and binding.origin == 'odoo' and not (force and own_master):
            # our own document: keep the version number and balance so the next update is accepted
            binding.write({'sync_token': str(data.get('SyncToken') or binding.sync_token),
                           'qbo_updated': (data.get('MetaData') or {}).get('LastUpdatedTime') or binding.qbo_updated,
                           'qbo_balance': num(data.get('Balance')) if 'Balance' in data else binding.qbo_balance,
                           'qbo_total': num(data.get('TotalAmt')) if 'TotalAmt' in data else binding.qbo_total})
            return _('Sent from Odoo; QuickBooks version noted.')
        if not connection.direction_in(key) and not (force or bulk):
            return _('Reading %s from QuickBooks is off.', entity)
        txn_date = to_date(data.get('TxnDate'))
        if txn_date and connection.import_from and txn_date < connection.import_from and not binding and \
                not (force or bulk):
            return _('Dated before "Read documents dated from".')
        method = getattr(self, f'_apply_{entity.lower()}', None)
        if entity in ('Customer', 'Vendor'):
            return self._apply_partner(connection, entity, data)
        if entity in ('Invoice', 'CreditMemo', 'Bill', 'VendorCredit'):
            return self._apply_move(connection, entity, data)
        if entity in ('Payment', 'BillPayment'):
            return self._apply_payment(connection, entity, data)
        if entity in ('SalesReceipt', 'RefundReceipt'):
            return self._apply_receipt(connection, entity, data)
        if entity in ('Purchase', 'Deposit', 'Transfer', 'JournalEntry'):
            return self._apply_entry(connection, entity, data)
        return method(connection, data) if method else _('Nothing to do.')

    def apply_removed(self, connection, entity, qbo_id, operation):
        """Voided or deleted in QuickBooks."""
        Binding = self.env['qbo.binding']
        binding = Binding.search([('connection_id', '=', connection.id), ('qbo_type', '=like', f'{entity}%'),
                                  ('qbo_id', '=', str(qbo_id))], limit=1)
        if not binding:
            return _('Not linked in Odoo; nothing to do.')
        binding.voided = True
        record = self.env[binding.res_model].browse(binding.res_id).exists()
        if not record:
            return _('Odoo record already removed.')
        done = _('voided') if operation == 'void' else _('deleted')
        if binding.res_model == 'account.payment':
            policy = connection.qbo_payment_policy
            if policy == 'cancel' and binding.origin == 'qbo':
                record.action_draft()
                record.action_cancel()
                return record, _('Payment cancelled in Odoo (it was %s in QuickBooks).', done)
            record.with_context(qbo_syncing=True).write({'qbo_state': 'error',
                                                         'qbo_error': _('%s in QuickBooks', done)})
            return record, NeedsAttention(_('Payment %(name)s was %(done)s in QuickBooks.', name=record.display_name,
                                            done=done), 'held')
        if binding.res_model == 'account.move':
            if connection.qbo_void_policy == 'cancel' and record.state != 'cancel' and \
                    record.payment_state in ('not_paid', False):
                record.button_draft()
                record.button_cancel()
                return record, _('%(name)s cancelled in Odoo (it was %(done)s in QuickBooks).',
                                 name=record.display_name, done=done)
            record.with_context(qbo_syncing=True).write({'qbo_state': 'error',
                                                         'qbo_error': _('%s in QuickBooks', done)})
            record.activity_schedule('mail.mail_activity_data_todo', user_id=(connection.responsible_user_id or
                                                                              self.env.user).id,
                                     summary=_('%s in QuickBooks', done.capitalize()),
                                     note=_('This document was %s in QuickBooks. Odoo keeps its own version; '
                                            'decide what to do with it.', done))
            return record, NeedsAttention(_('%(name)s was %(done)s in QuickBooks.', name=record.display_name,
                                            done=done), 'held')
        if binding.res_model in ('res.partner', 'product.product') and record.active:
            record.with_context(qbo_syncing=True).write({'active': False})
            return record, _('Archived in Odoo.')
        return record, _('Noted.')

    def _apply_list(self, connection, entity, data):
        model = LIST_ENTITIES[entity]
        if entity in ('Class', 'Department'):
            self.env[model].refresh(connection, connection._client())
            return _('Classes and locations read again.')
        method = self.env[model].refresh
        # a single entry: read the whole list again only for small lists
        if entity == 'Account':
            entry = self.env[model].by_qbo(connection, data.get('Id'))
            vals = {'name': data.get('Name'), 'number': data.get('AcctNum') or False,
                    'account_type': data.get('AccountType'), 'sub_type': data.get('AccountSubType'),
                    'classification': data.get('Classification'), 'active_in_qbo': data.get('Active', True) is not False,
                    'balance': num(data.get('CurrentBalance'))}
            if entry:
                entry.write(vals)
            else:
                entry = self.env[model].create(dict(vals, connection_id=connection.id, qbo_id=str(data['Id'])))
                entry.auto_map()
                if connection.import_create_accounts and not entry.account_id:
                    entry.action_create_odoo()
            return _('Account %s read.', entry.name)
        method(connection, connection._client())
        return _('%s list read again.', entity)

    # ================================================================== contacts
    def _find_partner(self, connection, data, entity):
        Partner = self.env['res.partner'].with_context(active_test=False)
        email = (data.get('PrimaryEmailAddr') or {}).get('Address')
        name = data.get('CompanyName') or data.get('DisplayName')
        mode = connection.partner_match
        partner = Partner.browse()
        tax_id = data.get('GSTIN') or data.get('PrimaryTaxIdentifier') or data.get('TaxIdentifier')
        if mode == 'vat' and tax_id and not tax_id.startswith('X'):
            partner = Partner.search([('vat', '=', tax_id)], limit=1)
        if not partner and email and mode in ('email', 'email_name', 'vat'):
            partner = Partner.search([('email', '=ilike', email), ('parent_id', '=', False)], limit=1)
        if not partner and mode in ('name', 'email_name', 'vat'):
            partner = Partner.search([('name', '=ilike', name), ('parent_id', '=', False)], limit=1)
            if not partner and data.get('DisplayName') and data.get('DisplayName') != name:
                partner = Partner.search([('name', '=ilike', data['DisplayName']), ('parent_id', '=', False)], limit=1)
        return partner

    def _address_vals(self, address):
        if not address:
            return {}
        vals = {'street': address.get('Line1') or False, 'street2': address.get('Line2') or False,
                'city': address.get('City') or False, 'zip': address.get('PostalCode') or False}
        code = to_alpha2(address.get('Country'))
        country = self.env['res.country'].search([('code', '=', code)], limit=1) if code else None
        if country:
            vals['country_id'] = country.id
            state_code = address.get('CountrySubDivisionCode')
            if state_code:
                state = self.env['res.country.state'].search([('country_id', '=', country.id), '|',
                                                              ('code', '=ilike', state_code),
                                                              ('name', '=ilike', state_code)], limit=1)
                if state:
                    vals['state_id'] = state.id
        return {k: v for k, v in vals.items() if v}

    def _partner_vals(self, connection, data, entity):
        name = data.get('CompanyName') or data.get('DisplayName') or ' '.join(
            p for p in [data.get('GivenName'), data.get('FamilyName')] if p)
        vals = {'name': name, 'is_company': bool(data.get('CompanyName')),
                'email': (data.get('PrimaryEmailAddr') or {}).get('Address') or False,
                'phone': (data.get('PrimaryPhone') or {}).get('FreeFormNumber') or False,
                'website': (data.get('WebAddr') or {}).get('URI') or False}
        if 'mobile' in self.env['res.partner']._fields and data.get('Mobile'):
            vals['mobile'] = data['Mobile'].get('FreeFormNumber')
        tax_id = data.get('GSTIN') or data.get('PrimaryTaxIdentifier') or data.get('TaxIdentifier')
        if tax_id and not tax_id.startswith('X'):
            vals['vat'] = tax_id
        if data.get('GSTRegistrationType') in dict(self.env['res.partner']._fields['qbo_gst_type'].selection):
            vals['qbo_gst_type'] = data['GSTRegistrationType']
        vals.update(self._address_vals(data.get('BillAddr')))
        if entity == 'Customer':
            vals['customer_rank'] = 1
        else:
            vals['supplier_rank'] = 1
        term = self.env['qbo.term.map'].by_qbo(connection, ref_id(data.get('SalesTermRef') or data.get('TermRef')))
        if term.payment_term_id:
            vals['property_supplier_payment_term_id' if entity == 'Vendor' else 'property_payment_term_id'] = \
                term.payment_term_id.id
        if data.get('Active') is False:
            vals['active'] = False
        return {k: v for k, v in vals.items() if v is not False or k == 'active'}

    def _apply_partner(self, connection, entity, data):
        Binding = self.env['qbo.binding']
        currency = ref_id(data.get('CurrencyRef'))
        home = (connection.home_currency_id or connection.company_id.currency_id).name
        qbo_type = entity if not currency or currency == home else f'{entity}.{currency}'
        partner = Binding.record_of(connection, qbo_type, data['Id'], 'res.partner')
        vals = self._partner_vals(connection, data, entity)
        self.env['qbo.field.map'].apply_in(connection, entity.lower(), data, vals, partner or None)
        if not partner:
            partner = self._find_partner(connection, data, entity)
            if partner:
                vals = {k: v for k, v in vals.items() if not partner[k] or k in ('customer_rank', 'supplier_rank')}
        if partner:
            if entity == 'Customer' and partner.customer_rank:
                vals.pop('customer_rank', None)
            if entity == 'Vendor' and partner.supplier_rank:
                vals.pop('supplier_rank', None)
            partner.with_context(qbo_syncing=True, no_vat_validation=True).write(vals)
            note = _('Contact %s updated.', partner.display_name)
        else:
            if not connection.import_create_partners:
                raise JobError(_('No Odoo contact matches %s and creating contacts is off.', data.get('DisplayName')),
                               'partner_missing')
            if connection.partner_category_id:
                vals['category_id'] = [(4, connection.partner_category_id.id)]
            parent_id = ref_id(data.get('ParentRef'))
            if parent_id and connection.sub_customers == 'child':
                parent = Binding.record_of(connection, entity, parent_id, 'res.partner')
                if parent:
                    vals['parent_id'] = parent.id
                    vals['type'] = 'other'
            partner = self.env['res.partner'].with_context(qbo_syncing=True, no_vat_validation=True).create(vals)
            note = _('Contact %s created.', partner.display_name)
        ship = self._address_vals(data.get('ShipAddr'))
        if ship and entity == 'Customer' and ship.get('street') != partner.street:
            delivery = partner.child_ids.filtered(lambda c: c.type == 'delivery')[:1]
            if delivery:
                delivery.with_context(qbo_syncing=True).write(ship)
            else:
                self.env['res.partner'].with_context(qbo_syncing=True).create(
                    dict(ship, parent_id=partner.id, type='delivery'))
        Binding.link(connection, partner, qbo_type, data, origin='qbo')
        return partner, note

    def partner_for(self, connection, entity, qbo_id):
        """Odoo contact for a QuickBooks customer or vendor ID, read and made when needed."""
        Binding = self.env['qbo.binding']
        binding = Binding.search([('connection_id', '=', connection.id), ('qbo_type', '=like', f'{entity}%'),
                                  ('qbo_id', '=', str(qbo_id)), ('res_model', '=', 'res.partner')], limit=1)
        if binding:
            partner = self.env['res.partner'].browse(binding.res_id).exists()
            if partner:
                return partner
        data = connection._client().read(entity, qbo_id)
        partner, _note = self._apply_partner(connection, entity, data)
        return partner

    # ================================================================== items
    def _apply_item(self, connection, data):
        Binding = self.env['qbo.binding']
        if data.get('Type') == 'Category':
            category = Binding.record_of(connection, 'Item', data['Id'], 'product.category')
            if not category:
                category = self.env['product.category'].search([('name', '=ilike', data.get('Name'))], limit=1) or \
                    self.env['product.category'].create({'name': data.get('Name')})
            Binding.link(connection, category, 'Item', data, origin='qbo')
            return category, _('Category %s', category.name)
        product = Binding.record_of(connection, 'Item', data['Id'], 'product.product')
        Product = self.env['product.product'].with_context(active_test=False)
        if not product:
            sku, name = data.get('Sku'), data.get('Name')
            mode = connection.product_match
            if sku and mode in ('sku', 'sku_name', 'barcode'):
                product = Product.search([('default_code', '=', sku)], limit=1)
                if not product and mode == 'barcode':
                    product = Product.search([('barcode', '=', sku)], limit=1)
            if not product and mode in ('name', 'sku_name'):
                product = Product.search([('name', '=ilike', name)], limit=1)
        vals = {'name': data.get('Name'), 'description_sale': data.get('Description') or False,
                'description_purchase': data.get('PurchaseDesc') or False}
        if data.get('Sku'):
            vals['default_code'] = data['Sku']
        if connection.export_sale_price or not product:
            vals['list_price'] = num(data.get('UnitPrice'))
        if num(data.get('PurchaseCost')):
            vals['standard_price'] = num(data['PurchaseCost'])
        Accounts = self.env['qbo.account.map']
        income = Accounts.by_qbo(connection, ref_id(data.get('IncomeAccountRef'))).account_id
        expense = Accounts.by_qbo(connection, ref_id(data.get('ExpenseAccountRef'))).account_id
        if income:
            vals['property_account_income_id'] = income.id
        if expense and data.get('Type') != 'Inventory':
            vals['property_account_expense_id'] = expense.id
        parent = ref_id(data.get('ParentRef'))
        if parent:
            category = Binding.record_of(connection, 'Item', parent, 'product.category')
            if category:
                vals['categ_id'] = category.id
        if data.get('Active') is False:
            vals['active'] = False
        self.env['qbo.field.map'].apply_in(connection, 'item', data, vals, product or None)
        if product:
            product.with_company(connection.company_id).with_context(qbo_syncing=True).write(
                {k: v for k, v in vals.items() if v is not False})
            note = _('Product %s updated.', product.display_name)
        else:
            if not connection.import_create_products:
                raise JobError(_('No Odoo product matches %s and creating products is off.', data.get('Name')),
                               'product_missing')
            vals['type'] = 'service' if data.get('Type') == 'Service' else 'consu'
            if data.get('Type') == 'Inventory' and 'is_storable' in self.env['product.template']._fields:
                vals['is_storable'] = True
            if connection.product_category_id and 'categ_id' not in vals:
                vals['categ_id'] = connection.product_category_id.id
            product = Product.with_company(connection.company_id).with_context(qbo_syncing=True).create(vals)
            note = _('Product %s created.', product.display_name)
        Binding.link(connection, product, 'Item', data, origin='qbo')
        return product, note

    def product_for(self, connection, qbo_id, cache=None):
        if not qbo_id:
            return self.env['product.product']
        if cache is not None and qbo_id in cache:
            return cache[qbo_id]
        product = self.env['qbo.binding'].record_of(connection, 'Item', qbo_id, 'product.product')
        if not product:
            data = connection._client().read('Item', qbo_id)
            if data.get('Type') in ('Category', 'Group'):
                product = self.env['product.product']
            else:
                product, _note = self._apply_item(connection, data)
        if cache is not None:
            cache[qbo_id] = product
        return product

    # ================================================================== shared document parts
    def _currency(self, connection, data):
        code = ref_id(data.get('CurrencyRef'))
        if not code:
            return connection.company_id.currency_id
        currency = self.env['res.currency'].with_context(active_test=False).search([('name', '=', code)], limit=1)
        if currency and not currency.active:
            currency.active = True
        return currency or connection.company_id.currency_id

    def _account(self, connection, qbo_id, what):
        entry = self.env['qbo.account.map'].by_qbo(connection, qbo_id)
        if not entry:
            self.env['qbo.account.map'].refresh(connection, connection._client())
            entry = self.env['qbo.account.map'].by_qbo(connection, qbo_id)
        if not entry.account_id and connection.import_create_accounts:
            entry.action_create_odoo()
        if not entry.account_id:
            raise JobError(_('The QuickBooks account "%(name)s" used for %(what)s is not mapped to an Odoo account.',
                             name=entry.name or qbo_id, what=what), 'not_mapped')
        return entry.account_id

    def _taxes(self, connection, code_id, use, txn_code_id=None):
        Map = self.env['qbo.tax.map']
        field = 'sale_tax_ids' if use == 'sale' else 'purchase_tax_ids'
        if code_id == 'NON' or not code_id:
            return self.env['account.tax']
        if code_id == 'TAX':
            entry = Map.by_qbo(connection, txn_code_id) if txn_code_id else Map.browse()
            if entry[field]:
                return entry[field]
            return self.env['account.tax']
        entry = Map.by_qbo(connection, code_id)
        if not entry:
            Map.refresh(connection, connection._client())
            entry = Map.by_qbo(connection, code_id)
        if entry.no_tax:
            return self.env['account.tax']
        if not entry[field] and connection.import_create_taxes:
            entry.action_create_odoo()
        if not entry[field] and (entry.sale_rate if use == 'sale' else entry.purchase_rate):
            raise JobError(_('The QuickBooks tax code "%s" is not mapped to Odoo taxes.', entry.name), 'not_mapped')
        return entry[field]

    def _journal(self, connection, kind):
        Journal = self.env['account.journal']
        explicit = {'sale': connection.sale_journal_id, 'purchase': connection.purchase_journal_id,
                    'general': connection.misc_journal_id}.get(kind)
        return explicit or Journal.search([('type', '=', kind), ('company_id', '=', connection.company_id.id)],
                                          limit=1)

    def _bank_journal(self, connection, account_qbo_id, method_qbo_id=None):
        Journal = self.env['account.journal']
        company = connection.company_id
        if account_qbo_id:
            account = self.env['qbo.account.map'].by_qbo(connection, account_qbo_id).account_id
            if account:
                journal = Journal.search([('default_account_id', '=', account.id), ('company_id', '=', company.id)],
                                         limit=1)
                if journal:
                    return journal
        if method_qbo_id:
            method = self.env['qbo.paymethod.map'].by_qbo(connection, method_qbo_id)
            if method.journal_id:
                return method.journal_id
        if connection.payment_journal_id:
            return connection.payment_journal_id
        return Journal.search([('type', '=', 'bank'), ('company_id', '=', company.id)], limit=1)

    def _line_vals(self, connection, line, use, txn_code_id, cache, entity):
        detail_type = line.get('DetailType')
        Dim = self.env['qbo.dimension.map']
        if detail_type in ('SalesItemLineDetail', 'ItemBasedExpenseLineDetail'):
            detail = line.get(detail_type) or {}
            product = self.product_for(connection, ref_id(detail.get('ItemRef')), cache)
            qty = num(detail.get('Qty')) or 1.0
            amount = num(line.get('Amount'))
            vals = {'product_id': product.id or False, 'name': line.get('Description') or product.display_name or '/',
                    'quantity': qty, 'price_unit': amount / qty if qty else amount,
                    'tax_ids': [(6, 0, self._taxes(connection, ref_id(detail.get('TaxCodeRef')), use, txn_code_id).ids)]}
            if not product:
                vals['account_id'] = self._fallback_account(connection, use).id
            distribution = Dim.distribution_for(connection, ref_id(detail.get('ClassRef')))
            if distribution:
                vals['analytic_distribution'] = distribution
            return vals
        if detail_type == 'AccountBasedExpenseLineDetail':
            detail = line.get(detail_type) or {}
            vals = {'name': line.get('Description') or '/', 'quantity': 1, 'price_unit': num(line.get('Amount')),
                    'account_id': self._account(connection, ref_id(detail.get('AccountRef')), entity).id,
                    'tax_ids': [(6, 0, self._taxes(connection, ref_id(detail.get('TaxCodeRef')), use, txn_code_id).ids)]}
            distribution = Dim.distribution_for(connection, ref_id(detail.get('ClassRef')))
            if distribution:
                vals['analytic_distribution'] = distribution
            return vals
        if detail_type == 'DiscountLineDetail':
            detail = line.get(detail_type) or {}
            account = self._account(connection, ref_id(detail.get('DiscountAccountRef')), _('discount')) \
                if detail.get('DiscountAccountRef') else self._fallback_account(connection, use)
            return {'name': _('Discount'), 'quantity': 1, 'price_unit': -num(line.get('Amount')),
                    'account_id': account.id}
        if detail_type == 'DescriptionOnly' and line.get('Description'):
            return {'display_type': 'line_note', 'name': line['Description']}
        return None

    def _fallback_account(self, connection, use):
        company = connection.company_id
        journal = self._journal(connection, 'sale' if use == 'sale' else 'purchase')
        return journal.default_account_id or self.env['account.account'].search(
            [('company_ids', 'in', company.id), ('account_type', '=', 'income' if use == 'sale' else 'expense')],
            limit=1)

    def _check_total(self, connection, move, data):
        total = num(data.get('TotalAmt'))
        if total and abs(total - move.amount_total) > (connection.total_tolerance or 0.0) + 0.0001:
            return _('QuickBooks total %(qbo).2f, Odoo total %(odoo).2f', qbo=total, odoo=move.amount_total)
        return None

    # ================================================================== invoices, bills and credit notes
    def _apply_move(self, connection, entity, data):
        Binding = self.env['qbo.binding']
        sale = entity in ('Invoice', 'CreditMemo', 'SalesReceipt', 'RefundReceipt')
        move = Binding.record_of(connection, entity, data['Id'], 'account.move')
        partner = self.partner_for(connection, 'Customer' if sale else 'Vendor',
                                   ref_id(data.get('CustomerRef') or data.get('VendorRef')))
        use = 'sale' if sale else 'purchase'
        txn_code = ref_id((data.get('TxnTaxDetail') or {}).get('TxnTaxCodeRef'))
        cache = {}
        lines = []
        for line in data.get('Line') or []:
            vals = self._line_vals(connection, line, use, txn_code, cache, entity)
            if vals:
                lines.append(vals)
        tax_total = num((data.get('TxnTaxDetail') or {}).get('TotalTax'))
        if connection.is_us and sale and tax_total and not any(ln.get('tax_ids') and ln['tax_ids'][0][2] for ln in lines):
            # US companies keep tax rates by address; without a mapped code the tax becomes its own line
            liability = self.env['qbo.account.map'].search([('connection_id', '=', connection.id),
                                                            ('sub_type', '=', 'GlobalTaxPayable')], limit=1).account_id \
                or self.env['account.account'].search([('company_ids', 'in', connection.company_id.id),
                                                       ('account_type', '=', 'liability_current')], limit=1)
            lines.append({'name': _('Sales tax'), 'quantity': 1, 'price_unit': tax_total, 'account_id': liability.id})
        vals = {'move_type': MOVE_TYPES[entity], 'partner_id': partner.id,
                'invoice_date': to_date(data.get('TxnDate')),
                'currency_id': self._currency(connection, data).id,
                'journal_id': self._journal(connection, 'sale' if sale else 'purchase').id,
                'ref': data.get('DocNumber') or False, 'payment_reference': data.get('DocNumber') or False,
                'narration': (data.get('CustomerMemo') or {}).get('value') or data.get('PrivateNote') or False}
        term = self.env['qbo.term.map'].by_qbo(connection, ref_id(data.get('SalesTermRef')))
        if term.payment_term_id:
            vals['invoice_payment_term_id'] = term.payment_term_id.id
        elif data.get('DueDate'):
            vals['invoice_date_due'] = to_date(data['DueDate'])
        self.env['qbo.field.map'].apply_in(connection, 'invoice' if sale else 'bill', data, vals, move or None)
        Move = self.env['account.move'].with_company(connection.company_id).with_context(qbo_syncing=True,
                                                                                         check_move_validity=False)
        if move:
            if move.payment_state not in ('not_paid', False) and move.state == 'posted':
                Binding.link(connection, move, entity, data, origin='qbo')
                return move, NeedsAttention(_('%s changed in QuickBooks but is already paid in Odoo; change it by '
                                              'hand if needed.', move.name), 'held')
            if move.state == 'posted':
                move.button_draft()
            move.with_context(qbo_syncing=True).write(dict(vals, invoice_line_ids=[(5, 0, 0)] +
                                                           [(0, 0, ln) for ln in lines]))
            note = _('%s updated.', move.name)
        else:
            move = Move.create(dict(vals, invoice_line_ids=[(0, 0, ln) for ln in lines]))
            note = _('%s created.', move.display_name)
        Binding.link(connection, move, entity, data, origin='qbo')
        mismatch = self._check_total(connection, move, data)
        if mismatch:
            move.with_context(qbo_syncing=True).write({'qbo_state': 'mismatch', 'qbo_error': mismatch})
            return move, NeedsAttention(_('%(name)s left in draft: %(diff)s.', name=move.display_name, diff=mismatch),
                                        'total_mismatch')
        if connection.import_state == 'posted' and move.state == 'draft':
            move.action_post()
        move.with_context(qbo_syncing=True).write({'qbo_state': 'sent', 'qbo_error': False})
        return move, note

    # ================================================================== payments
    def _linked(self, connection, data, types):
        out = []
        for line in data.get('Line') or []:
            for linked in line.get('LinkedTxn') or []:
                if linked.get('TxnType') in types:
                    out.append((linked['TxnType'], str(linked['TxnId']), num(line.get('Amount'))))
        return out

    def _move_of(self, connection, txn_type, txn_id):
        move = self.env['qbo.binding'].record_of(connection, txn_type, txn_id, 'account.move')
        if move:
            return move
        if connection.direction_in(ENTITY_DIRECTION[txn_type]):
            data = connection._client().read(txn_type, txn_id)
            move, _note = self._apply_move(connection, txn_type, data)
            return move
        return self.env['account.move']

    def _apply_payment(self, connection, entity, data):
        Binding = self.env['qbo.binding']
        customer = entity == 'Payment'
        if Binding.record_of(connection, entity, data['Id'], 'account.payment'):
            return _('Payment already in Odoo.')
        doc_types = ('Invoice', 'CreditMemo') if customer else ('Bill', 'VendorCredit')
        links = self._linked(connection, data, doc_types)
        moves = self.env['account.move']
        missing = []
        for txn_type, txn_id, _amount in links:
            move = self._move_of(connection, txn_type, txn_id)
            if move:
                moves |= move
            else:
                missing.append(f'{txn_type} {txn_id}')
        if missing:
            raise JobError(_('The documents this payment settles are not in Odoo: %s.', ', '.join(missing)),
                           'linked_missing', retry=True)
        draft = moves.filtered(lambda m: m.state == 'draft')
        if draft:
            draft.action_post()
        total = num(data.get('TotalAmt'))
        partner = self.partner_for(connection, 'Customer' if customer else 'Vendor',
                                   ref_id(data.get('CustomerRef') or data.get('VendorRef')))
        if float_is_zero(total, precision_digits=2):
            # a credit applied to an invoice: match them in Odoo
            lines = moves.line_ids.filtered(lambda ln: ln.account_id.account_type in ('asset_receivable',
                                                                                      'liability_payable')
                                            and not ln.reconciled)
            if lines:
                lines.reconcile()
            return moves[:1], _('Credit applied in Odoo.')
        if customer:
            account_qbo = ref_id(data.get('DepositToAccountRef'))
        else:
            account_qbo = ref_id((data.get('CheckPayment') or {}).get('BankAccountRef') or
                                 (data.get('CreditCardPayment') or {}).get('CCAccountRef'))
        journal = self._bank_journal(connection, account_qbo, ref_id(data.get('PaymentMethodRef')))
        currency = self._currency(connection, data)
        day = to_date(data.get('TxnDate')) or fields.Date.context_today(self)
        memo = data.get('PaymentRefNum') or data.get('DocNumber') or _('QuickBooks %s', data['Id'])
        invoices = moves.filtered(lambda m: m.move_type in ('out_invoice', 'in_invoice') and
                                  m.payment_state in ('not_paid', 'partial'))
        ctx = dict(self.env.context, qbo_syncing=True)
        if invoices:
            vals = {'payment_date': day, 'journal_id': journal.id, 'amount': total, 'currency_id': currency.id,
                    'group_payment': True, 'communication': memo, 'payment_difference_handling': 'open'}
            short = self._short_by(connection, invoices, currency, total, links)
            if short:
                vals.update(payment_difference_handling='reconcile',
                            writeoff_account_id=connection.writeoff_account_id.id,
                            writeoff_label=_('Difference with QuickBooks'))
            wizard = self.env['account.payment.register'].with_company(connection.company_id).with_context(
                ctx, force_payment_move=True, active_model='account.move', active_ids=invoices.ids).create(vals)
            payment = wizard._create_payments()
        else:
            Payment = self.env['account.payment'].with_company(connection.company_id)
            payment = Payment.with_context(ctx, force_payment_move=True).create({
                'payment_type': 'inbound' if customer else 'outbound', 'partner_type': 'customer' if customer
                else 'supplier', 'partner_id': partner.id, 'amount': total, 'date': day, 'journal_id': journal.id,
                'currency_id': currency.id, 'memo': memo})
            payment.action_post()
        payment = payment[:1]
        credits = moves.filtered(lambda m: m.move_type in ('out_refund', 'in_refund'))
        if credits and invoices:
            lines = (credits | invoices).line_ids.filtered(
                lambda ln: ln.account_id.account_type in ('asset_receivable', 'liability_payable') and not ln.reconciled)
            if lines:
                lines.reconcile()
        Binding.link(connection, payment, entity, data, origin='qbo')
        payment.with_context(qbo_syncing=True).write({'qbo_state': 'sent', 'qbo_error': False})
        return payment, _('Payment %s recorded.', payment.display_name)

    def _short_by(self, connection, invoices, currency, total, links):
        """How much the payment is short of closing the invoices, when that is small enough to write off.
        Only when QuickBooks applied the whole payment to these documents, so it means the same as paid there."""
        if not connection.writeoff_max or not connection.writeoff_account_id:
            return 0.0
        if any(inv.currency_id != currency for inv in invoices):
            return 0.0
        applied = sum(amount for txn_type, _id, amount in links if txn_type in ('Invoice', 'Bill'))
        if float_compare(applied, total, precision_digits=2) != 0:
            return 0.0
        short = sum(invoices.mapped('amount_residual')) - total
        if 0.0 < short <= connection.writeoff_max + 0.00001:
            return short
        return 0.0

    # ================================================================== sales receipts
    def _apply_receipt(self, connection, entity, data):
        Binding = self.env['qbo.binding']
        if Binding.record_of(connection, entity, data['Id'], 'account.move'):
            return _('Already in Odoo.')
        data = dict(data)
        if not data.get('CustomerRef'):
            raise JobError(_('The sales receipt has no customer; set one in QuickBooks.'), 'partner_missing')
        move, note = self._apply_move(connection, entity, data)
        if isinstance(note, NeedsAttention) or move.state != 'posted':
            return move, note
        journal = self._bank_journal(connection, ref_id(data.get('DepositToAccountRef')),
                                     ref_id(data.get('PaymentMethodRef')))
        wizard = self.env['account.payment.register'].with_company(connection.company_id).with_context(
            force_payment_move=True, qbo_syncing=True, active_model='account.move', active_ids=move.ids).create({
                'payment_date': move.invoice_date, 'journal_id': journal.id,
                'communication': data.get('PaymentRefNum') or move.name})
        wizard._create_payments()
        return move, _('%s created and paid.', move.display_name)

    # ================================================================== journal entries, expenses, deposits
    def _entry_lines(self, connection, entity, data):
        Dim = self.env['qbo.dimension.map']
        lines = []
        if entity == 'JournalEntry':
            for line in data.get('Line') or []:
                detail = line.get('JournalEntryLineDetail')
                if not detail:
                    continue
                amount = num(line.get('Amount'))
                sign = 1 if detail.get('PostingType') == 'Debit' else -1
                partner = self.env['res.partner']
                ent = detail.get('Entity') or {}
                if ent.get('EntityRef'):
                    kind = ent.get('Type') if ent.get('Type') in ('Customer', 'Vendor') else None
                    if kind:
                        partner = self.partner_for(connection, kind, ref_id(ent['EntityRef']))
                lines.append({'name': line.get('Description') or data.get('DocNumber') or '/',
                              'account_id': self._account(connection, ref_id(detail.get('AccountRef')), entity).id,
                              'amount': sign * amount, 'partner_id': partner.id or False,
                              'analytic_distribution': Dim.distribution_for(connection, ref_id(detail.get('ClassRef')),
                                                                            ref_id(detail.get('DepartmentRef')))})
            return lines
        if entity == 'Purchase':
            total = 0.0
            for line in data.get('Line') or []:
                detail = line.get('AccountBasedExpenseLineDetail')
                if not detail:
                    detail = line.get('ItemBasedExpenseLineDetail')
                    if not detail:
                        continue
                    product = self.product_for(connection, ref_id(detail.get('ItemRef')))
                    account = product.product_tmpl_id.get_product_accounts().get('expense') if product else None
                    if not account:
                        account = self._fallback_account(connection, 'purchase')
                else:
                    account = self._account(connection, ref_id(detail.get('AccountRef')), entity)
                amount = num(line.get('Amount'))
                sign = -1 if data.get('Credit') else 1
                total += sign * amount
                lines.append({'name': line.get('Description') or data.get('DocNumber') or '/', 'account_id': account.id,
                              'amount': sign * amount, 'partner_id': False,
                              'analytic_distribution': Dim.distribution_for(connection, ref_id(detail.get('ClassRef')))})
            tax = num((data.get('TxnTaxDetail') or {}).get('TotalTax'))
            if tax:
                tax_account = self.env['account.account'].search([('company_ids', 'in', connection.company_id.id),
                                                                  ('account_type', '=', 'asset_current')], limit=1)
                lines.append({'name': _('Tax'), 'account_id': tax_account.id, 'amount': tax, 'partner_id': False})
                total += tax
            lines.append({'name': data.get('PaymentType') or _('Payment'), 'partner_id': False,
                          'account_id': self._account(connection, ref_id(data.get('AccountRef')), entity).id,
                          'amount': -total})
            return lines
        if entity == 'Deposit':
            total = 0.0
            for line in data.get('Line') or []:
                detail = line.get('DepositLineDetail') or {}
                account_id = ref_id(detail.get('AccountRef'))
                if not account_id and line.get('LinkedTxn'):
                    undeposited = self.env['qbo.account.map'].search([('connection_id', '=', connection.id),
                                                                      ('sub_type', '=', 'UndepositedFunds')], limit=1)
                    account_id = undeposited.qbo_id
                amount = num(line.get('Amount'))
                total += amount
                lines.append({'name': line.get('Description') or _('Deposit'), 'partner_id': False,
                              'account_id': self._account(connection, account_id, entity).id, 'amount': -amount})
            lines.append({'name': _('Deposit'), 'partner_id': False, 'amount': total,
                          'account_id': self._account(connection, ref_id(data.get('DepositToAccountRef')), entity).id})
            return lines
        if entity == 'Transfer':
            amount = num(data.get('Amount'))
            return [{'name': _('Transfer'), 'amount': amount, 'partner_id': False,
                     'account_id': self._account(connection, ref_id(data.get('ToAccountRef')), entity).id},
                    {'name': _('Transfer'), 'amount': -amount, 'partner_id': False,
                     'account_id': self._account(connection, ref_id(data.get('FromAccountRef')), entity).id}]
        return lines

    def _apply_entry(self, connection, entity, data):
        Binding = self.env['qbo.binding']
        move = Binding.record_of(connection, entity, data['Id'], 'account.move')
        currency = self._currency(connection, data)
        company_currency = connection.company_id.currency_id
        rate = num(data.get('ExchangeRate')) or 1.0
        line_vals = []
        for line in self._entry_lines(connection, entity, data):
            amount = line.pop('amount')
            balance = amount * rate if currency != company_currency else amount
            vals = dict(line, debit=balance if balance > 0 else 0.0, credit=-balance if balance < 0 else 0.0)
            if currency != company_currency:
                vals.update(currency_id=currency.id, amount_currency=amount)
            if not vals.get('analytic_distribution'):
                vals.pop('analytic_distribution', None)
            line_vals.append(vals)
        if not line_vals:
            return _('Nothing to record.')
        # roundings of the rate: put the cents on the last line so the entry balances
        diff = round(sum(v['debit'] - v['credit'] for v in line_vals), 2)
        if diff:
            last = line_vals[-1]
            if last['credit']:
                last['credit'] += diff
            else:
                last['debit'] -= diff
        vals = {'move_type': 'entry', 'date': to_date(data.get('TxnDate')),
                'journal_id': self._journal(connection, 'general').id,
                'ref': ' '.join(p for p in [entity, data.get('DocNumber')] if p),
                'line_ids': [(0, 0, v) for v in line_vals]}
        Move = self.env['account.move'].with_company(connection.company_id).with_context(qbo_syncing=True)
        if move:
            if move.state == 'posted':
                move.button_draft()
            move.write(dict(vals, line_ids=[(5, 0, 0)] + vals['line_ids']))
            note = _('%s updated.', move.name)
        else:
            move = Move.create(vals)
            note = _('%s created.', move.display_name)
        Binding.link(connection, move, entity, data, origin='qbo')
        if connection.import_state == 'posted':
            move.action_post()
        return move, note

    # ================================================================== bulk reading
    @api.model
    def queue_entity(self, connection, entity, where=None, topic='import', run_now=False):
        """Queue every QuickBooks record of one type (optionally filtered) for reading."""
        client = connection._client()
        Job = self.env['qbo.job']
        count = 0
        jobs = Job.browse()
        for row in client.query(f'SELECT * FROM {entity}' + (f' WHERE {where}' if where else ''), entity):
            jobs |= Job.enqueue(connection, 'pull', qbo_type=entity, qbo_id=row['Id'], payload={'data': row,
                                                                                                'bulk': True},
                                reference=row.get('DocNumber') or row.get('DisplayName') or row.get('Name'),
                                topic=topic, priority=self._priority(entity))
            count += 1
        if run_now:
            jobs.sorted(lambda j: -j.priority).run()
        return count

    def _priority(self, entity):
        order = ['Customer', 'Vendor', 'Item', 'Invoice', 'CreditMemo', 'Bill', 'VendorCredit', 'SalesReceipt',
                 'RefundReceipt', 'JournalEntry', 'Purchase', 'Deposit', 'Transfer', 'Payment', 'BillPayment']
        return 100 - order.index(entity) * 5 if entity in order else 0


class QboCdc(models.AbstractModel):
    """Regular change check: one call returns every changed record of the chosen types."""
    _name = 'qbo.cdc'
    _description = 'QuickBooks change check'

    def entities(self, connection):
        out = ['Account', 'Term', 'PaymentMethod']
        for entity, key in ENTITY_DIRECTION.items():
            if connection.direction_in(key):
                out.append(entity)
        # documents sent from Odoo: voids, deletes and payments made in QuickBooks come back
        for entity, key in (('Invoice', 'invoices'), ('CreditMemo', 'invoices'), ('Bill', 'bills'),
                            ('VendorCredit', 'bills'), ('Payment', 'payments'), ('BillPayment', 'bill_payments')):
            if connection.direction_out(key) and entity not in out:
                out.append(entity)
        return out

    @api.model
    def pull(self, connection):
        now = fields.Datetime.now()
        config = self.env['qbo.config']
        since = connection.cdc_cursor or now - timedelta(days=1)
        since = max(since, now - timedelta(days=29))
        since -= timedelta(minutes=config.get('cdc_overlap_minutes'))
        client = connection._client()
        Job = self.env['qbo.job']
        Binding = self.env['qbo.binding']
        changes = client.cdc(self.entities(connection), since.strftime('%Y-%m-%dT%H:%M:%SZ'))
        count = 0
        for entity, rows in changes.items():
            for row in rows:
                deleted = row.get('status') == 'Deleted'
                updated = (row.get('MetaData') or {}).get('LastUpdatedTime')
                binding = Binding.search([('connection_id', '=', connection.id), ('qbo_type', '=like', f'{entity}%'),
                                          ('qbo_id', '=', str(row.get('Id')))], limit=1)
                if not deleted and binding and binding.qbo_updated == updated:
                    continue
                if not deleted and entity in ENTITY_DIRECTION and not binding and \
                        not connection.direction_in(ENTITY_DIRECTION[entity]):
                    continue
                operation = 'deleted' if deleted else ('void' if row.get('PrivateNote', '').startswith('Voided')
                                                       and not num(row.get('TotalAmt')) else 'updated')
                Job.enqueue(connection, 'pull', qbo_type=entity, qbo_id=row['Id'], operation=operation,
                            payload=None if deleted else {'data': row}, topic='change check',
                            reference=row.get('DocNumber') or row.get('DisplayName') or row.get('Name'),
                            priority=self.env['qbo.import']._priority(entity))
                count += 1
        connection.cdc_cursor = now
        return count

    @api.model
    @tracked('changes')
    def _cron_pull(self):
        for connection in self.env['qbo.connection'].search([('state', '=', 'connected'), ('sync_active', '=', True)]):
            try:
                self.pull(connection)
            except QboError as exc:
                _logger.warning('QuickBooks %s: change check failed: %s', connection.id, exc)
        self.env['qbo.job']._trigger_worker()


def compare_amounts(a, b, digits=2):
    return float_compare(a, b, precision_digits=digits)
