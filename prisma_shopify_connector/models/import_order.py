import logging
from collections import defaultdict
from datetime import timedelta

from odoo import _, api, fields, models
from odoo.exceptions import UserError
from odoo.tools import float_is_zero, float_round

from ..lib import queries as Q
from ..lib.client import make_gid
from .customer_sync import email_of, phone_of
from .shopify_job import JobError, NeedsAttention

_logger = logging.getLogger(__name__)

PAID_LIKE = {'PAID', 'PARTIALLY_REFUNDED', 'REFUNDED'}
RISK_LEVELS = {'high': {'CANCEL'}, 'medium': {'CANCEL', 'INVESTIGATE'}, 'none': set()}


def _amount(money_set):
    try:
        return float(((money_set or {}).get('shopMoney') or {}).get('amount') or 0.0)
    except (TypeError, ValueError):
        return 0.0


def _is_email(text):
    return bool(text) and '@' in text and ' ' not in text.strip()


def _person(first, last):
    return ' '.join(p for p in ((first or '').strip(), (last or '').strip()) if p)


class ShopifyOrderImport(models.AbstractModel):
    _name = 'shopify.order.import'
    _description = 'Shopify order import'

    def _amt(self, money_set):
        """Amount of a Shopify money set, in the currency chosen on the store."""
        key = self.env.context.get('shopify_money', 'shopMoney')
        money = (money_set or {}).get(key) or (money_set or {}).get('shopMoney') or {}
        try:
            return float(money.get('amount') or 0.0)
        except (TypeError, ValueError):
            return 0.0

    # ------------------------------------------------------------------ queue
    @api.model
    def queue_orders(self, store, since=None):
        store.ensure_one()
        started = fields.Datetime.now()
        since = since or store.last_order_sync or store.import_orders_from or (started - timedelta(days=7))
        since = since - timedelta(minutes=5)  # overlap: an order saved during the last run is not missed
        query = f"updated_at:>='{since.strftime('%Y-%m-%dT%H:%M:%SZ')}' status:any"
        Job = self.env['shopify.job']
        count = 0
        for node in store._client().paginate(Q.ORDERS, {'query': query}, ['orders']):
            if self._skip_reason(store, node, quiet=True) == 'old':
                continue
            existing = self.env['sale.order'].search(
                [('shopify_store_id', '=', store.id), ('shopify_order_id', '=', node['id'])], limit=1)
            if existing and existing.shopify_updated_at and \
                    existing.shopify_updated_at >= self._dt(node.get('updatedAt')):
                continue
            Job.enqueue(store, 'order', node['id'], payload=node, reference=node.get('name'))
            count += 1
        store.last_order_sync = started
        return count

    @api.model
    def _process_job(self, job):
        store = job.store_id
        node = job.payload_data()
        if not node or 'lineItems' not in node:
            node = self._fetch(store, job.shopify_id)
        if not node:
            return _('The order no longer exists in Shopify.')
        if node.get('name') and not job.reference:
            job.reference = node['name']
        order, note = self.import_order(store, node)
        if order:
            job.link_record(order)
        return note

    def _fetch(self, store, shopify_id):
        return store._client().execute(Q.ORDER, {'id': make_gid('Order', shopify_id)}).get('order')

    def _dt(self, value):
        if not value:
            return False
        return fields.Datetime.to_datetime(value.replace('T', ' ').replace('Z', '')[:19])

    def _skip_reason(self, store, node, quiet=False):
        if node.get('test') and not store.import_test_orders:
            return 'test'
        if (node.get('sourceName') or '').lower() == 'pos' and not store.import_pos_orders:
            return 'pos'
        shipped = node.get('displayFulfillmentStatus') or 'UNFULFILLED'
        wanted = {'FULFILLED': store.import_fulfilled, 'PARTIALLY_FULFILLED': store.import_partially_fulfilled}
        if not wanted.get(shipped, store.import_unfulfilled):
            return 'shipping'
        created = self._dt(node.get('createdAt'))
        if store.import_orders_from and created and created < store.import_orders_from:
            return 'old'
        return None

    # ------------------------------------------------------------------ main
    @api.model
    def import_order(self, store, node):
        """Create or update the sales order for a Shopify order. Returns (order, note)."""
        if store.currency_mode == 'presentment' and not self.env.context.get('shopify_money'):
            return self.with_context(shopify_money='presentmentMoney').import_order(store, node)
        SaleOrder = self.env['sale.order']
        order = SaleOrder.search([('shopify_store_id', '=', store.id), ('shopify_order_id', '=', node['id'])], limit=1)
        if order:
            return order, self._update_order(store, order, node)

        reason = self._skip_reason(store, node)
        if reason == 'test':
            return None, _('Test order skipped (switch on "Import test orders" to take them).')
        if reason == 'old':
            return None, _('Order placed before the import start date, skipped.')
        if reason == 'pos':
            return None, _('Point of sale order skipped (switch on "Point of sale orders" to take them).')
        if reason == 'shipping':
            return None, _('Shipping status %s is not imported for this store.',
                           node.get('displayFulfillmentStatus') or 'UNFULFILLED')
        if node.get('cancelledAt'):
            return None, _('Cancelled in Shopify before it reached Odoo, skipped.')
        status = node.get('displayFinancialStatus') or ''
        if status not in self._allowed_statuses(store):
            return None, _('Payment status %s is not imported for this store; it comes in once it changes.', status)

        partner, invoice_addr, delivery_addr = self._resolve_partner(store, node)
        vals = self._order_vals(store, node, partner, invoice_addr, delivery_addr)
        fpos = self.env['account.fiscal.position'].browse(vals.get('fiscal_position_id'))
        line_vals, expected_total, carrier = self._line_vals(store, node, fpos)
        vals['order_line'] = [(0, 0, lv) for lv in line_vals]
        carrier = carrier or store.default_carrier_id
        if carrier:
            vals['carrier_id'] = carrier.id
        rule = self.env['shopify.order.rule'].find_rule(store, node, self._amt(node.get('totalPriceSet')))
        self._apply_rule(rule, vals)
        if store.sync_order_tags and node.get('tags'):
            vals.setdefault('tag_ids', []).extend((4, t.id) for t in self._order_tags(node['tags']))
        vals['shopify_risk'] = ((node.get('risk') or {}).get('recommendation') or 'NONE')
        order = SaleOrder.with_context(mail_create_nosubscribe=True).create(vals)
        if store.tax_mode == 'shopify':
            self._fix_rounding(store, order, expected_total)
        if node.get('note') and store.note_mode == 'chatter':
            order.message_post(body=_('Note from the customer: %s', node['note']))
        self.env['shopify.field.map'].apply(store, 'order', order, node)
        msg = _('Imported %(name)s as %(order)s', name=node.get('name'), order=order.name)
        if rule and rule.hold:
            order.shopify_hold_reason = _('Rule %s keeps it as a quotation', rule.name)
            return order, _('%(msg)s. Kept as a quotation by rule %(rule)s', msg=msg, rule=rule.name)
        if vals['shopify_risk'] in RISK_LEVELS[store.risk_hold]:
            order.shopify_hold_reason = _('Shopify recommends %s', vals['shopify_risk'].lower())
            order.message_post(body=_('Held: Shopify rates this order as risky (%s). Check it, then press '
                                      'Run Shopify workflow.', vals['shopify_risk'].lower()))
            # the order is kept as a quotation; the job goes to Needs attention without undoing it
            return order, NeedsAttention(_('%(msg)s. Held: Shopify recommends %(rec)s', msg=msg,
                                           rec=vals['shopify_risk'].lower()), 'on_hold')
        notes = self.run_workflow(store, order, node)
        return order, '. '.join([msg] + notes)

    def _apply_rule(self, rule, vals):
        if not rule:
            return
        if rule.warehouse_id:
            vals['warehouse_id'] = rule.warehouse_id.id
        if rule.team_id:
            vals['team_id'] = rule.team_id.id
        if rule.user_id:
            vals['user_id'] = rule.user_id.id
        if rule.workflow_id:
            vals['shopify_workflow_id'] = rule.workflow_id.id
        if rule.tag_ids:
            vals.setdefault('tag_ids', []).extend((4, t.id) for t in rule.tag_ids)
        vals['shopify_rule_id'] = rule.id

    def _order_tags(self, tags):
        Tag = self.env['crm.tag']
        out = Tag
        for name in tags:
            name = (name or '').strip()
            if name:
                out |= Tag.search([('name', '=ilike', name)], limit=1) or Tag.create({'name': name})
        return out

    def _allowed_statuses(self, store):
        allowed = set()
        if store.import_paid:
            allowed |= PAID_LIKE
        if store.import_partially_paid:
            allowed.add('PARTIALLY_PAID')
        if store.import_authorized:
            allowed.add('AUTHORIZED')
        if store.import_pending:
            allowed.add('PENDING')
        return allowed

    # ------------------------------------------------------------------ partner
    def _country(self, addr):
        code = (addr or {}).get('countryCodeV2')
        return self.env['res.country'].search([('code', '=', code)], limit=1) if code else self.env['res.country']

    def _state(self, addr, country):
        code = (addr or {}).get('provinceCode')
        if not (code and country):
            return self.env['res.country.state']
        return self.env['res.country.state'].search([('country_id', '=', country.id), ('code', '=', code)], limit=1)

    def _address_vals(self, addr):
        country = self._country(addr)
        return {
            'street': addr.get('address1') or False,
            'street2': addr.get('address2') or False,
            'city': addr.get('city') or False,
            'zip': addr.get('zip') or False,
            'country_id': country.id or False,
            'state_id': self._state(addr, country).id or False,
            'phone': addr.get('phone') or False,
        }

    def _address_name(self, addr):
        if not addr:
            return ''
        return addr.get('name') or _person(addr.get('firstName'), addr.get('lastName'))

    def _customer_name(self, node):
        """Never an email when anything better exists (see the brief, item 4)."""
        customer = node.get('customer') or {}
        candidates = [
            _person(customer.get('firstName'), customer.get('lastName')),
            self._address_name(customer.get('defaultAddress')),
            self._address_name(node.get('billingAddress')),
            self._address_name(node.get('shippingAddress')),
        ]
        for name in candidates:
            if name and not _is_email(name):
                return name
        return email_of(customer) or node.get('email') or _('Shopify customer')

    def _resolve_partner(self, store, node):
        Partner = self.env['res.partner']
        Binding = self.env['shopify.customer.binding']
        customer = node.get('customer') or {}
        email = (email_of(customer) or node.get('email') or '').strip()
        partner = Binding.find_partner(store, customer.get('id'))
        company_domain = [('company_id', 'in', (False, store.company_id.id))]
        if not partner and email and store.customer_match != 'none':
            partner = Partner.search([('email', '=ilike', email), ('parent_id', '=', False)] + company_domain,
                                     limit=1)
        phone = phone_of(customer) or node.get('phone')
        if not partner and phone and store.customer_match == 'email_phone':
            partner = Partner.search([('phone', '=', phone)] + company_domain, limit=1)
        if not partner and (customer or email) and store.create_customers:
            base_addr = customer.get('defaultAddress') or node.get('billingAddress') or node.get('shippingAddress') or {}
            vals = {
                'name': self._customer_name(node),
                'email': email or False,
                'phone': phone_of(customer) or node.get('phone') or base_addr.get('phone') or False,
                'customer_rank': 1,
                'company_id': False,
            }
            if base_addr:
                vals.update({k: v for k, v in self._address_vals(base_addr).items() if v})
                if base_addr.get('company'):
                    if store.customer_company:
                        vals['parent_id'] = self._company_partner(base_addr['company'], base_addr).id
                    else:
                        vals['company_name'] = base_addr['company']
            partner = Partner.create(vals)
        elif partner and _is_email(partner.name):
            better = self._customer_name(node)
            if not _is_email(better):
                partner.name = better
        if partner and customer.get('id') and not Binding.find_partner(store, customer['id']):
            Binding.create({'store_id': store.id, 'partner_id': partner.id, 'shopify_id': customer['id']})
        if not partner:
            partner = store.fallback_partner_id
        if not partner:
            raise JobError(_('The order has no customer and the store has no fallback customer.'),
                           kind='customer_missing')
        invoice = self._child_address(partner, node.get('billingAddress'), 'invoice')
        delivery = self._child_address(partner, node.get('shippingAddress'), 'delivery')
        return partner, invoice, delivery

    def _company_partner(self, name, addr):
        Partner = self.env['res.partner']
        company = Partner.search([('parent_id', '=', False), ('name', '=ilike', name.strip()),
                                  ('email', '=', False)], limit=1)
        if not company:
            company = Partner.create(dict({k: v for k, v in self._address_vals(addr).items() if v},
                                          name=name.strip(), customer_rank=1))
        return company

    def _child_address(self, partner, addr, kind):
        if not addr or not (addr.get('address1') or addr.get('city')):
            return partner
        vals = self._address_vals(addr)
        name = self._address_name(addr) or partner.name

        def same(p):
            return (p.street or False) == vals['street'] and (p.zip or False) == vals['zip'] \
                and (p.country_id.id or False) == vals['country_id']

        if same(partner) and (name == partner.name):
            return partner
        for child in partner.child_ids.filtered(lambda c: c.type == kind):
            if same(child) and child.name == name:
                return child
        return self.env['res.partner'].create(dict(vals, name=name, type=kind, parent_id=partner.id))

    # ------------------------------------------------------------------ order values
    def _pricelist(self, store, currency_code):
        currency = self.env['res.currency'].with_context(active_test=False).search([('name', '=', currency_code)], limit=1)
        if store.pricelist_id and (not currency or store.pricelist_id.currency_id == currency):
            return store.pricelist_id
        if not currency or (currency == store.company_id.currency_id and not store.pricelist_id):
            # same currency as the company: no pricelist needed, prices come from Shopify anyway
            return store.pricelist_id
        if not currency.active:
            currency.active = True
        # a pricelist in another currency needs the pricelist feature, or Settings would offer to archive it
        feature = self.env.ref('product.group_product_pricelist')
        employee = self.env.ref('base.group_user').sudo()
        if feature not in employee.implied_ids:
            employee.write({'implied_ids': [(4, feature.id)]})
        Pricelist = self.env['product.pricelist']
        pricelist = Pricelist.search([('currency_id', '=', currency.id),
                                      ('company_id', 'in', (False, store.company_id.id))], limit=1)
        return pricelist or Pricelist.create({'name': f'Shopify {currency.name}', 'currency_id': currency.id,
                                              'company_id': store.company_id.id})

    def _gateway(self, store, node):
        name = (node.get('paymentGatewayNames') or ['manual'])[0] or 'manual'
        gateway = self.env['shopify.gateway'].search([('store_id', '=', store.id), ('name', '=', name)], limit=1)
        if not gateway:
            gateway = self.env['shopify.gateway'].create({'store_id': store.id, 'name': name})
        return gateway

    def _order_vals(self, store, node, partner, invoice_addr, delivery_addr):
        gateway = self._gateway(store, node)
        note_parts = []
        if node.get('note') and store.note_mode == 'note':
            note_parts.append(node['note'])
        for attr in node.get('customAttributes') or []:
            note_parts.append(f"{attr.get('key')}: {attr.get('value')}")
        vals = {
            'partner_id': partner.id,
            'partner_invoice_id': invoice_addr.id,
            'partner_shipping_id': delivery_addr.id,
            'company_id': store.company_id.id,
            'client_order_ref': node.get('name'),
            'origin': f"Shopify {node.get('name')}",
            'date_order': self._dt(node.get('processedAt') or node.get('createdAt')) or fields.Datetime.now(),
            'shopify_store_id': store.id,
            'shopify_order_id': node['id'],
            'shopify_order_name': node.get('name'),
            'shopify_financial_status': node.get('displayFinancialStatus'),
            'shopify_fulfillment_status': node.get('displayFulfillmentStatus'),
            'shopify_gateway': gateway.name,
            'shopify_updated_at': self._dt(node.get('updatedAt')),
            'fiscal_position_id': False,
        }
        currency_code = node.get('presentmentCurrencyCode') if self.env.context.get('shopify_money') == 'presentmentMoney' \
            else node.get('currencyCode')
        pricelist = self._pricelist(store, currency_code or node.get('currencyCode'))
        if pricelist:
            vals['pricelist_id'] = pricelist.id
        if store.order_name_mode == 'shopify':
            vals['name'] = f"{store.order_prefix or ''}{(node.get('name') or '').lstrip('#')}"
        if store.warehouse_id:
            vals['warehouse_id'] = store.warehouse_id.id
        if store.team_id:
            vals['team_id'] = store.team_id.id
        if store.user_id:
            vals['user_id'] = store.user_id.id
        terms = gateway.payment_term_id or store.payment_term_id
        if terms:
            vals['payment_term_id'] = terms.id
        if store.tax_mode == 'odoo':
            fpos = store.fiscal_position_id or self.env['account.fiscal.position'].with_company(
                store.company_id)._get_fiscal_position(partner, delivery=delivery_addr)
            vals['fiscal_position_id'] = fpos.id or False
        if note_parts:
            vals['note'] = '<br/>'.join(note_parts)
        return vals

    def _taxes(self, store, tax_lines, included):
        """Odoo taxes matching Shopify tax lines (one per rate and title)."""
        Tax = self.env['account.tax'].with_context(active_test=False)
        taxes = self.env['account.tax']
        company = store.company_id
        for tl in tax_lines or []:
            rate = float(tl.get('rate') or 0.0)
            if float_is_zero(rate, precision_digits=6):
                continue
            percent = float_round(rate * 100, precision_digits=4)
            domain = [('company_id', '=', company.id), ('type_tax_use', '=', 'sale'),
                      ('amount_type', '=', 'percent'), ('amount', '=', percent),
                      ('price_include', '=', included), ('active', '=', True)]
            title = (tl.get('title') or '').strip()
            tax = self.env['shopify.tax.map'].find(store, title, percent)
            if tax:
                taxes |= tax
                continue
            if title:
                tax = Tax.search(domain + [('name', '=ilike', f'{title}%')], limit=1)
            tax = tax or Tax.search(domain, limit=1)
            if not tax:
                tax = self._create_tax(company, title, percent, included)
            taxes |= tax
        return taxes

    def _create_tax(self, company, title, percent, included):
        label = f"{title or _('Tax')} {percent:g}%"
        name = f"{label} {_('incl.') if included else ''} (Shopify)".replace('  ', ' ')
        template = company.account_sale_tax_id
        vals = {
            'name': name,
            'invoice_label': label,
            'amount': percent,
            'amount_type': 'percent',
            'type_tax_use': 'sale',
            'company_id': company.id,
            'price_include_override': 'tax_included' if included else 'tax_excluded',
            'country_id': (company.account_fiscal_country_id or company.country_id).id,
        }
        if template and template.tax_group_id:
            vals['tax_group_id'] = template.tax_group_id.id
        tax = self.env['account.tax'].create(vals)
        if template:
            # reuse the accounts of the company's default sales tax so the tax amounts land
            # on the right account straight away
            for kind in ('invoice_repartition_line_ids', 'refund_repartition_line_ids'):
                src = template[kind].filtered(lambda l: l.repartition_type == 'tax')[:1]
                dst = tax[kind].filtered(lambda l: l.repartition_type == 'tax')[:1]
                if src and dst and src.account_id:
                    dst.account_id = src.account_id
        return tax

    def _find_line_product(self, store, li):
        Binding = self.env['shopify.variant.binding']
        variant_id = (li.get('variant') or {}).get('id')
        if variant_id:
            vb = Binding.search([('store_id', '=', store.id), ('shopify_id', '=', variant_id)], limit=1)
            if vb:
                return vb.product_id
        if li.get('isGiftCard'):
            return store.gift_card_product_id
        sku = li.get('sku')
        if sku:
            product = self.env['product.product'].search(
                [('default_code', '=', sku), ('company_id', 'in', (False, store.company_id.id))], limit=2)
            if len(product) == 1:
                return product
        product_id = (li.get('product') or {}).get('id')
        if product_id and store.create_products:
            node = self.env['shopify.product.import']._fetch(store, product_id)
            if node:
                self.env['shopify.product.import']._import_node(store, node)
                if variant_id:
                    vb = Binding.search([('store_id', '=', store.id), ('shopify_id', '=', variant_id)], limit=1)
                    if vb:
                        return vb.product_id
        return self.env['product.product']

    def _line_description(self, li):
        text = li.get('name') or li.get('title') or ''
        for attr in li.get('customAttributes') or []:
            key = (attr.get('key') or '').strip()
            if not key:
                continue
            # keys starting with an underscore are hidden from the buyer but still matter to the warehouse
            text += f"\n{key.lstrip('_')}: {attr.get('value')}"
        return text

    def _odoo_taxes(self, store, product, fpos):
        taxes = product.taxes_id.filtered(lambda t: t.company_id == store.company_id)
        return fpos.map_tax(taxes) if fpos else taxes

    def _line_taxes(self, store, tax_lines, included, product, fpos):
        if store.tax_mode == 'odoo':
            return self._odoo_taxes(store, product, fpos)
        return self._taxes(store, tax_lines, included)

    def _line_vals(self, store, node, fpos=None):
        """Order lines and the total Odoo should reach."""
        fpos = fpos or self.env['account.fiscal.position']
        included = bool(node.get('taxesIncluded'))
        has_refunds = bool(node.get('refunds'))
        lines = []
        discounts = defaultdict(float)     # tax ids -> discount amount
        missing = []
        refunded_lines_total = 0.0
        for li in (node.get('lineItems') or {}).get('nodes') or []:
            qty = li.get('currentQuantity') if has_refunds else li.get('quantity')
            qty = qty or 0
            original_qty = li.get('quantity') or 0
            if not qty:
                continue
            product = self._find_line_product(store, li)
            if not product:
                missing.append(li.get('sku') or li.get('name') or li.get('title'))
                continue
            taxes = self._line_taxes(store, li.get('taxLines'), included, product, fpos)
            discount = sum(self._amt(d.get('allocatedAmountSet')) for d in li.get('discountAllocations') or [])
            if original_qty and qty != original_qty:
                discount = discount * qty / original_qty
            if discount:
                discounts[tuple(sorted(taxes.ids))] += discount
            lines.append({
                'product_id': product.id,
                'name': self._line_description(li),
                'product_uom_qty': qty,
                'price_unit': self._amt(li.get('originalUnitPriceSet')),
                'tax_ids': [(6, 0, taxes.ids)],
                'shopify_line_id': li['id'],
            })
        if missing:
            raise JobError(_('No Odoo product for: %s', ', '.join(str(m) for m in missing)), kind='product_missing')

        carrier = self.env['delivery.carrier']
        for sl in (node.get('shippingLines') or {}).get('nodes') or []:
            price = self._amt(sl.get('originalPriceSet'))
            discounted = self._amt(sl.get('discountedPriceSet'))
            mapping = self.env['shopify.shipping.map'].find(store, sl)
            ship_product = mapping.product_id or mapping.carrier_id.product_id or store.shipping_product_id
            taxes = self._line_taxes(store, sl.get('taxLines'), included, ship_product, fpos)
            if mapping.carrier_id and not carrier:
                carrier = mapping.carrier_id
            if not price and not discounted:
                continue
            product = mapping.product_id or mapping.carrier_id.product_id or store.shipping_product_id
            lines.append({
                'product_id': product.id,
                'name': sl.get('title') or store.shipping_product_id.name,
                'product_uom_qty': 1,
                'price_unit': price,
                'tax_ids': [(6, 0, taxes.ids)],
                'is_delivery': True,
            })
            if price - discounted > 0.0001:
                discounts[tuple(sorted(taxes.ids))] += price - discounted

        for tax_ids, amount in discounts.items():
            lines.append({
                'product_id': store.discount_product_id.id,
                'name': _('Discount'),
                'product_uom_qty': 1,
                'price_unit': -amount,
                'tax_ids': [(6, 0, list(tax_ids))],
            })

        if store.analytic_account_id:
            distribution = {str(store.analytic_account_id.id): 100}
            for line in lines:
                line['analytic_distribution'] = distribution

        tip = self._amt(node.get('totalTipReceivedSet'))
        if tip:
            lines.append({'product_id': store.tip_product_id.id, 'name': _('Tip'), 'product_uom_qty': 1,
                          'price_unit': tip, 'tax_ids': [(6, 0, [])]})

        expected = self._amt(node.get('totalPriceSet'))
        if has_refunds:
            refunded = self._amt(node.get('totalRefundedSet'))
            for refund in node.get('refunds') or []:
                for rli in (refund.get('refundLineItems') or {}).get('nodes') or []:
                    refunded_lines_total += self._amt(rli.get('subtotalSet')) + self._amt(rli.get('totalTaxSet'))
            shipping_refund = round(refunded - refunded_lines_total, 2)
            if shipping_refund > 0.004:
                lines.append({'product_id': store.shipping_product_id.id, 'name': _('Shipping refunded'),
                              'product_uom_qty': 1, 'price_unit': -shipping_refund, 'tax_ids': [(6, 0, [])],
                              'is_delivery': True})
            expected = expected - refunded
        return lines, expected, carrier

    def _fix_rounding(self, store, order, expected_total):
        diff = order.currency_id.round(expected_total - order.amount_total)
        if order.currency_id.is_zero(diff):
            return
        if abs(diff) > self.env['shopify.config'].get('rounding_limit'):
            raise JobError(_('Odoo total %(odoo).2f differs from Shopify total %(shop).2f by %(diff).2f.',
                             odoo=order.amount_total, shop=expected_total, diff=diff), kind='total_mismatch')
        self.env['sale.order.line'].create({
            'order_id': order.id,
            'product_id': store.discount_product_id.id,
            'name': _('Rounding difference with Shopify'),
            'product_uom_qty': 1,
            'price_unit': diff,
            'tax_ids': [(6, 0, [])],
        })
        _logger.info('Shopify %s: rounding line of %s on %s', store.domain, diff, order.name)

    # ------------------------------------------------------------------ workflow
    def _workflow(self, store, order):
        if order.shopify_workflow_id:
            return order.shopify_workflow_id
        gateway = self.env['shopify.gateway'].search(
            [('store_id', '=', store.id), ('name', '=', order.shopify_gateway)], limit=1)
        return gateway.workflow_id or store.default_workflow_id

    @api.model
    def run_workflow(self, store, order, node=None):
        """Do whatever is left of the order workflow. Safe to call again on the same order."""
        notes = []
        workflow = self._workflow(store, order)
        if not workflow or not workflow.confirm_order:
            return notes
        if order.state in ('draft', 'sent'):
            order.with_context(mail_notrack=True).action_confirm()
            order.shopify_hold_reason = False
        if order.state != 'sale':
            return notes
        fulfilled = (node or {}).get('displayFulfillmentStatus', order.shopify_fulfillment_status) == 'FULFILLED'
        if fulfilled:
            pickings = order.picking_ids.filtered(lambda p: p.state not in ('done', 'cancel'))
            pickings.shopify_fulfillment_state = 'skipped'
            if store.validate_fulfilled and pickings:
                self._validate_pickings(pickings)
                notes.append(_('delivery validated (already fulfilled in Shopify)'))
        if not workflow.create_invoice:
            return notes
        invoices = order.invoice_ids.filtered(lambda m: m.move_type == 'out_invoice' and m.state != 'cancel')
        if not invoices:
            try:
                invoices = order._create_invoices()
            except UserError as exc:
                notes.append(_('no invoice yet: %s', exc))
                return notes
            if workflow.sale_journal_id:
                invoices.journal_id = workflow.sale_journal_id
            notes.append(_('invoice created'))
        if not workflow.post_invoice:
            return notes
        drafts = invoices.filtered(lambda m: m.state == 'draft')
        if drafts:
            drafts.action_post()
            notes.append(_('invoice posted'))
            if workflow.send_invoice_email:
                notes += self._email_invoices(drafts)
        status = (node or {}).get('displayFinancialStatus') or order.shopify_financial_status
        unpaid = invoices.filtered(lambda m: m.state == 'posted' and m.payment_state in ('not_paid', 'partial'))
        if workflow.register_payment and status in PAID_LIKE and unpaid:
            self._pay(unpaid, workflow, node)
            notes.append(_('invoice paid'))
        return notes

    def _email_invoices(self, invoices):
        notes = []
        for invoice in invoices.filtered(lambda m: m.partner_id.email and not m.is_move_sent):
            try:
                invoice._generate_and_send(allow_fallback_pdf=True)
                notes.append(_('invoice emailed'))
            except Exception as exc:  # sending must never undo the order
                _logger.warning('Shopify: invoice %s not emailed: %s', invoice.name, exc)
                notes.append(_('invoice not emailed: %s', exc))
        return notes

    def _validate_pickings(self, pickings):
        for picking in pickings.with_context(shopify_skip_fulfillment=True):
            if picking.state == 'draft':
                picking.action_confirm()
            if picking.state != 'assigned':
                picking.action_assign()
            for move in picking.move_ids:
                move.quantity = move.product_uom_qty
            picking.move_ids.picked = True
            picking.with_context(skip_backorder=True, skip_sms=True,
                                 skip_immediate=True, cancel_backorder=True).button_validate()

    def _pay(self, invoices, workflow, node):
        """Register the payment of the whole invoice in the workflow journal."""
        wizard = self.env['account.payment.register'].with_context(
            active_model='account.move', active_ids=invoices.ids).create({
                'journal_id': workflow.journal_id.id,
                'payment_date': fields.Date.context_today(self),
            })
        wizard._create_payments()

    # ------------------------------------------------------------------ updates
    def _update_order(self, store, order, node):
        notes = []
        updated_at = self._dt(node.get('updatedAt'))
        if order.shopify_updated_at and updated_at and updated_at < order.shopify_updated_at:
            return _('Older version of the order, ignored.')
        order.write({
            'shopify_financial_status': node.get('displayFinancialStatus'),
            'shopify_fulfillment_status': node.get('displayFulfillmentStatus'),
            'shopify_updated_at': updated_at,
        })
        if order.state in ('draft', 'sent'):
            # nothing is committed yet on a quotation: keep its note and delivery address current
            vals = {}
            if node.get('note') and node['note'] not in (order.note and str(order.note) or ''):
                vals['note'] = node['note']
            if node.get('shippingAddress'):
                delivery = self._child_address(order.partner_id, node['shippingAddress'], 'delivery')
                if delivery != order.partner_shipping_id:
                    vals['partner_shipping_id'] = delivery.id
            if vals:
                order.write(vals)
                notes.append(_('quotation refreshed'))
        if node.get('cancelledAt') and not order.shopify_cancelled:
            notes.append(self._cancel(order))
        elif not order.shopify_hold_reason and order.state in ('draft', 'sent', 'sale'):
            notes += self.run_workflow(store, order, node)
        if node.get('refunds') and store.import_refunds:
            notes += self._refunds(store, order, node)
        if order.state == 'sale' and not node.get('cancelledAt'):
            current = {li['id']: li.get('currentQuantity') for li in (node.get('lineItems') or {}).get('nodes') or []}
            refunded = self._refunded_qty(node)
            for line in order.order_line.filtered('shopify_line_id'):
                expected = (current.get(line.shopify_line_id) or 0) + refunded.get(line.shopify_line_id, 0)
                if line.shopify_line_id in current and abs(expected - line.product_uom_qty) > 0.0001:
                    order.message_post(body=_(
                        'Shopify changed the quantity of %(line)s to %(qty)s after the order was confirmed. '
                        'Update this order by hand if needed.', line=line.name.split('\n')[0], qty=expected))
                    notes.append(_('quantity change flagged on the order'))
        return '. '.join([_('Updated %s', order.name)] + [n for n in notes if n])

    @api.model
    def queue_cancel(self, orders):
        Job = self.env['shopify.job']
        for order in orders:
            store = order.shopify_store_id
            if not (store.cancel_in_shopify and order.shopify_order_id and not order.shopify_cancelled):
                continue
            job = Job.enqueue(store, 'cancel', order.shopify_order_id, reference=order.shopify_order_name, priority=5)
            job.link_record(order)
        Job._trigger_worker()

    @api.model
    def _process_cancel_job(self, job):
        store = job.store_id
        order = self.env['sale.order'].browse(job.res_id).exists()
        if order and order.shopify_cancelled:
            return _('Already cancelled in Shopify.')
        variables = {
            'orderId': job.shopify_id, 'reason': store.cancel_reason, 'restock': store.cancel_restock,
            'notifyCustomer': store.cancel_notify,
            'staffNote': _('Cancelled in Odoo (%s)', order.name if order else ''),
        }
        if store.cancel_refund:
            variables['refundMethod'] = {'originalPaymentMethodsRefund': True}
        data = store._client().execute(Q.ORDER_CANCEL, variables)
        errors = (data.get('orderCancel') or {}).get('orderCancelUserErrors') or []
        if errors:
            raise JobError(_('Shopify did not cancel the order: %s', '; '.join(e.get('message', '') for e in errors)),
                           kind='rejected')
        if order:
            order.shopify_cancelled = True
            order.message_post(body=_('Cancelled in Shopify too.'))
        return _('Cancelled in Shopify')

    def _refunded_qty(self, node):
        out = defaultdict(float)
        for refund in node.get('refunds') or []:
            for rli in (refund.get('refundLineItems') or {}).get('nodes') or []:
                out[(rli.get('lineItem') or {}).get('id')] += rli.get('quantity') or 0
        return out

    def _cancel(self, order):
        delivered = order.picking_ids.filtered(lambda p: p.state == 'done' and p.picking_type_code == 'outgoing')
        posted = order.invoice_ids.filtered(lambda m: m.state == 'posted')
        if delivered or posted:
            raise JobError(_('%s is cancelled in Shopify but is already delivered or invoiced in Odoo.', order.name),
                           kind='cannot_cancel')
        order.with_context(disable_cancel_warning=True, shopify_from_shopify=True).action_cancel()
        order.shopify_cancelled = True
        return _('cancelled')

    def _refunds(self, store, order, node):
        notes = []
        Move = self.env['account.move']
        invoice = order.invoice_ids.filtered(lambda m: m.move_type == 'out_invoice' and m.state == 'posted')[:1]
        included = bool(node.get('taxesIncluded'))
        for refund in node.get('refunds') or []:
            if Move.search_count([('shopify_refund_id', '=', refund['id'])]):
                continue
            if not invoice:
                order.message_post(body=_('Shopify refund of %(amount).2f recorded; no posted invoice to credit.',
                                          amount=self._amt(refund.get('totalRefundedSet'))))
                notes.append(_('refund noted, no invoice to credit'))
                continue
            lines = []
            line_total = 0.0
            for rli in (refund.get('refundLineItems') or {}).get('nodes') or []:
                qty = rli.get('quantity') or 0
                if not qty:
                    continue
                so_line = order.order_line.filtered(lambda l: l.shopify_line_id == (rli.get('lineItem') or {}).get('id'))[:1]
                subtotal = self._amt(rli.get('subtotalSet'))
                tax = self._amt(rli.get('totalTaxSet'))
                line_total += subtotal + tax
                price = (subtotal + tax) / qty if included else subtotal / qty
                lines.append((0, 0, {
                    'product_id': so_line.product_id.id or store.discount_product_id.id,
                    'name': so_line.name or _('Refunded item'),
                    'quantity': qty,
                    'price_unit': price,
                    'tax_ids': [(6, 0, so_line.tax_ids.ids)],
                    'sale_line_ids': [(6, 0, so_line.ids)] if so_line else False,
                }))
            rest = round(self._amt(refund.get('totalRefundedSet')) - line_total, 2)
            if rest > 0.004:
                lines.append((0, 0, {'product_id': store.shipping_product_id.id, 'name': _('Shipping refund'),
                                     'quantity': 1, 'price_unit': rest, 'tax_ids': [(6, 0, [])]}))
            if not lines:
                continue
            credit = Move.create({
                'move_type': 'out_refund',
                'partner_id': invoice.partner_id.id,
                'journal_id': invoice.journal_id.id,
                'currency_id': invoice.currency_id.id,
                'company_id': invoice.company_id.id,
                'reversed_entry_id': invoice.id,
                'invoice_origin': order.name,
                'ref': _('Shopify refund %s', node.get('name')),
                'shopify_refund_id': refund['id'],
                'invoice_line_ids': lines,
            })
            credit.action_post()
            notes.append(_('credit note %s', credit.name))
        for refund in node.get('refunds') or []:
            note = self._restock_return(store, order, refund)
            if note:
                notes.append(note)
        return notes

    def _restock_return(self, store, order, refund):
        """A return delivery for refunded items that Shopify put back in stock."""
        if not store.refund_returns:
            return None
        if order.picking_ids.filtered(lambda p: p.shopify_refund_id == refund['id']):
            return None
        qty_by_line = defaultdict(float)
        for rli in (refund.get('refundLineItems') or {}).get('nodes') or []:
            if (rli.get('restockType') or 'NO_RESTOCK') in ('RETURN', 'CANCEL', 'LEGACY_RESTOCK') and rli.get('quantity'):
                qty_by_line[(rli.get('lineItem') or {}).get('id')] += rli['quantity']
        if not qty_by_line:
            return None
        done = order.picking_ids.filtered(lambda p: p.state == 'done' and p.picking_type_code == 'outgoing')
        if not done:
            return None
        picking = done[:1]
        ret = picking._create_return()
        for move in ret.move_ids:
            origin = move.origin_returned_move_id or move.move_orig_ids[:1]
            line_id = origin.sale_line_id.shopify_line_id or move.sale_line_id.shopify_line_id
            qty = min(qty_by_line.get(line_id, 0.0), origin.quantity or 0.0)
            if qty <= 0:
                move.unlink()
                continue
            move.product_uom_qty = qty
            qty_by_line[line_id] -= qty
        if not ret.move_ids:
            ret.unlink()
            return None
        ret.shopify_refund_id = refund['id']
        ret.action_confirm()
        if store.validate_returns:
            ret.action_assign()
            for move in ret.move_ids:
                move.quantity = move.product_uom_qty
            ret.move_ids.picked = True
            ret.with_context(skip_backorder=True, cancel_backorder=True).button_validate()
        return _('return %s', ret.name)
