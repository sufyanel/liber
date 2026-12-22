from datetime import timedelta

from odoo import _, api, fields, models
from odoo.exceptions import UserError

from ..lib import queries as Q
from ..lib.client import make_gid


def email_of(customer):
    return ((customer.get('defaultEmailAddress') or {}).get('emailAddress') or customer.get('email') or '').strip()


def phone_of(customer):
    return (customer.get('defaultPhoneNumber') or {}).get('phoneNumber') or customer.get('phone') or False


class ShopifyCustomerSync(models.AbstractModel):
    _name = 'shopify.customer.sync'
    _description = 'Shopify customer sync'

    @api.model
    def queue_customers(self, store, since=None, query=None):
        store.ensure_one()
        started = fields.Datetime.now()
        if query is None:
            since = since or store.last_customer_sync
            query = f"updated_at:>='{(since - timedelta(minutes=5)).strftime('%Y-%m-%dT%H:%M:%SZ')}'" if since else None
        count = 0
        for node in store._client().paginate(Q.CUSTOMERS, {'query': query or None}, ['customers']):
            self.env['shopify.job'].enqueue(store, 'customer', node['id'], payload=node,
                                            reference=' '.join(filter(None, [node.get('firstName'), node.get('lastName')]))
                                            or email_of(node))
            count += 1
        store.last_customer_sync = started
        return count

    @api.model
    def _process_job(self, job):
        store = job.store_id
        node = job.payload_data()
        if not node or 'id' not in node or 'defaultAddress' not in node:
            node = store._client().execute(Q.CUSTOMER, {'id': make_gid('Customer', job.shopify_id)}).get('customer')
        if not node:
            return _('The customer no longer exists in Shopify.')
        partner, created = self.import_customer(store, node)
        job.link_record(partner)
        return _('Created %s', partner.name) if created else _('Updated %s', partner.name)

    def _order_importer(self):
        return self.env['shopify.order.import']

    @api.model
    def import_customer(self, store, node):
        """Create or update the contact of a Shopify customer. Returns (partner, created)."""
        Binding = self.env['shopify.customer.binding']
        Partner = self.env['res.partner']
        importer = self._order_importer()
        email = email_of(node)
        partner = Binding.find_partner(store, node['id'])
        if not partner and email:
            partner = Partner.search([('email', '=ilike', email), ('parent_id', '=', False),
                                      ('company_id', 'in', (False, store.company_id.id))], limit=1)
        fake_order = {'customer': node, 'email': email}
        name = importer._customer_name(fake_order)
        addr = node.get('defaultAddress') or {}
        vals = {'phone': phone_of(node) or addr.get('phone') or False}
        if addr:
            vals.update({k: v for k, v in importer._address_vals(addr).items() if v})
        created = False
        if partner:
            if name and (partner.name != name) and not ('@' in name and ' ' not in name):
                vals['name'] = name
            partner.write({k: v for k, v in vals.items() if v})
        else:
            vals.update(name=name, email=email or False, customer_rank=1, company_id=False)
            if addr.get('company'):
                vals['company_name'] = addr['company']
            partner = Partner.create(vals)
            created = True
        if not Binding.find_partner(store, node['id']):
            Binding.create({'store_id': store.id, 'partner_id': partner.id, 'shopify_id': node['id']})
        if store.customer_tags and node.get('tags'):
            partner.category_id = [(4, cat.id) for cat in self._categories(node['tags'])]
        if node.get('note') and not partner.comment:
            partner.comment = node['note']
        self.env['shopify.field.map'].apply(store, 'customer', partner, node)
        return partner, created

    def _categories(self, tags):
        Category = self.env['res.partner.category']
        cats = Category
        for tag in tags:
            tag = (tag or '').strip()
            if tag:
                cats |= Category.search([('name', '=ilike', tag)], limit=1) or Category.create({'name': tag})
        return cats

    @api.model
    def export_partners(self, store, partners):
        """Create or update Shopify customers from Odoo contacts. Returns (created, updated)."""
        client = store._client()
        Binding = self.env['shopify.customer.binding']
        created = updated = 0
        for partner in partners:
            if not partner.email and not partner.phone:
                raise UserError(_('%s has no email or phone; Shopify needs one of them.', partner.display_name))
            first, _sep, last = (partner.name or '').partition(' ')
            customer = {'firstName': first, 'lastName': last or None, 'email': partner.email or None,
                        'phone': partner.phone or None, 'note': partner.comment and str(partner.comment) or None,
                        'tags': partner.category_id.mapped('name')}
            if partner.street or partner.city:
                customer['addresses'] = [{
                    'address1': partner.street or '', 'address2': partner.street2 or '', 'city': partner.city or '',
                    'zip': partner.zip or '', 'countryCode': partner.country_id.code or None,
                    'provinceCode': partner.state_id.code or None, 'firstName': first, 'lastName': last or '',
                }]
            binding = Binding.search([('store_id', '=', store.id), ('partner_id', '=', partner.id)], limit=1)
            if binding:
                customer['id'] = binding.shopify_id
                customer.pop('addresses', None)  # keep the addresses kept in Shopify
                client.mutate(Q.CUSTOMER_UPDATE, {'input': customer}, 'customerUpdate')
                updated += 1
            else:
                result = client.mutate(Q.CUSTOMER_CREATE, {'input': customer}, 'customerCreate')
                Binding.create({'store_id': store.id, 'partner_id': partner.id,
                                'shopify_id': (result.get('customer') or {}).get('id')})
                created += 1
        return created, updated
