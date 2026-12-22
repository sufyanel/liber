import json
import logging

from odoo import _, api, fields, models
from odoo.exceptions import ValidationError

_logger = logging.getLogger(__name__)

TARGET_MODELS = {
    'order': 'sale.order',
    'product': 'product.template',
    'variant': 'product.product',
    'customer': 'res.partner',
}
SUPPORTED_TYPES = ('char', 'text', 'html', 'integer', 'float', 'monetary', 'boolean', 'selection', 'date', 'datetime')


class ShopifyOrderRule(models.Model):
    """Route orders: the first active rule whose conditions all match is applied."""
    _name = 'shopify.order.rule'
    _description = 'Shopify Order Rule'
    _order = 'store_id, sequence, id'

    name = fields.Char(required=True)
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    store_id = fields.Many2one('shopify.store', required=True, ondelete='cascade', index=True)
    company_id = fields.Many2one(related='store_id.company_id', store=True)

    # conditions (empty means any)
    tag = fields.Char('Order tag is', help='Matches one of the Shopify order tags, any case.')
    source_name = fields.Char('Sales channel is', help='Shopify source name, for example web, pos, shopify_draft_order, or an app id.')
    gateway = fields.Char('Payment gateway contains')
    shipping_title = fields.Char('Shipping method contains')
    country_ids = fields.Many2many('res.country', string='Shipping country is')
    min_total = fields.Float('Total from')
    max_total = fields.Float('Total up to', help='0 means no upper limit.')

    # actions (empty means keep the store default)
    warehouse_id = fields.Many2one('stock.warehouse', check_company=True)
    team_id = fields.Many2one('crm.team', 'Sales team', check_company=True)
    user_id = fields.Many2one('res.users', 'Salesperson')
    workflow_id = fields.Many2one('shopify.workflow', check_company=True)
    tag_ids = fields.Many2many('crm.tag', string='Add tags')
    hold = fields.Boolean('Keep as quotation', help='Import the order but do not run the workflow.')

    def _matches(self, node, total):
        self.ensure_one()
        tags = {t.strip().lower() for t in node.get('tags') or []}
        if self.tag and self.tag.strip().lower() not in tags:
            return False
        if self.source_name and (node.get('sourceName') or '').lower() != self.source_name.strip().lower():
            return False
        if self.gateway and not any(self.gateway.lower() in (g or '').lower() for g in node.get('paymentGatewayNames') or []):
            return False
        if self.shipping_title:
            titles = [(s.get('title') or '') for s in (node.get('shippingLines') or {}).get('nodes') or []]
            if not any(self.shipping_title.lower() in t.lower() for t in titles):
                return False
        if self.country_ids:
            code = ((node.get('shippingAddress') or {}).get('countryCodeV2')) or ''
            if code not in self.country_ids.mapped('code'):
                return False
        if self.min_total and total < self.min_total:
            return False
        if self.max_total and total > self.max_total:
            return False
        return True

    @api.model
    def find_rule(self, store, node, total):
        for rule in self.search([('store_id', '=', store.id)]):
            if rule._matches(node, total):
                return rule
        return self


class ShopifyShippingMap(models.Model):
    _name = 'shopify.shipping.map'
    _description = 'Shopify Shipping Method'
    _order = 'store_id, sequence, id'

    store_id = fields.Many2one('shopify.store', required=True, ondelete='cascade', index=True)
    company_id = fields.Many2one(related='store_id.company_id', store=True)
    sequence = fields.Integer(default=10)
    title = fields.Char('Shopify method contains', help='Part of the shipping line title, any case.')
    code = fields.Char('Shopify code is')
    carrier_id = fields.Many2one('delivery.carrier', 'Odoo carrier', check_company=True)
    product_id = fields.Many2one('product.product', 'Product on the order line',
                                 help='Leave empty to use the carrier product, then the store shipping product.')

    @api.constrains('title', 'code')
    def _check_condition(self):
        for rec in self:
            if not (rec.title or rec.code):
                raise ValidationError(_('Give a title or a code to recognise the shipping method.'))

    @api.model
    def find(self, store, shipping_line):
        title = (shipping_line.get('title') or '').lower()
        code = (shipping_line.get('code') or '').lower()
        for rec in self.search([('store_id', '=', store.id)]):
            if rec.code and rec.code.lower() == code:
                return rec
            if rec.title and rec.title.lower() in title:
                return rec
        return self


class ShopifyTaxMap(models.Model):
    _name = 'shopify.tax.map'
    _description = 'Shopify Tax'
    _order = 'store_id, title, rate'

    store_id = fields.Many2one('shopify.store', required=True, ondelete='cascade', index=True)
    company_id = fields.Many2one(related='store_id.company_id', store=True)
    title = fields.Char('Shopify tax title', help='Leave empty to match any title with this rate.')
    rate = fields.Float('Rate (%)', digits=(16, 4), required=True)
    tax_id = fields.Many2one('account.tax', 'Odoo tax', required=True, check_company=True,
                             domain="[('type_tax_use', '=', 'sale')]")

    @api.model
    def find(self, store, title, percent):
        candidates = self.search([('store_id', '=', store.id)])
        title = (title or '').strip().lower()
        best = self.env['account.tax']
        for rec in candidates:
            if abs(rec.rate - percent) > 0.00005:
                continue
            if rec.title and rec.title.strip().lower() == title:
                return rec.tax_id
            if not rec.title and not best:
                best = rec.tax_id
        return best


class ShopifyFieldMap(models.Model):
    """Copy any value Shopify sends into any Odoo field, without code."""
    _name = 'shopify.field.map'
    _description = 'Shopify Field Mapping'
    _order = 'store_id, target, sequence, id'

    store_id = fields.Many2one('shopify.store', required=True, ondelete='cascade', index=True)
    company_id = fields.Many2one(related='store_id.company_id', store=True)
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    target = fields.Selection([('order', 'Sales order'), ('product', 'Product'), ('variant', 'Product variant'),
                               ('customer', 'Customer')], required=True, default='order')
    target_model = fields.Char(compute='_compute_target_model')
    source = fields.Char('Shopify value', required=True,
                         help='Path in the Shopify data. Examples: note, sourceName, shippingAddress.city, '
                              'customAttributes.Gift message, metafield:custom.material, tags')
    field_id = fields.Many2one('ir.model.fields', 'Odoo field', required=True, ondelete='cascade',
                               domain="[('model', '=', target_model), ('store', '=', True), ('readonly', '=', False), "
                                      "('ttype', 'in', %s)]" % (list(SUPPORTED_TYPES),))
    only_when_empty = fields.Boolean('Only fill empty fields')

    @api.depends('target')
    def _compute_target_model(self):
        for rec in self:
            rec.target_model = TARGET_MODELS.get(rec.target)

    @api.constrains('field_id', 'target')
    def _check_field(self):
        for rec in self:
            if rec.field_id.model != TARGET_MODELS[rec.target]:
                raise ValidationError(_('The field %(f)s does not belong to %(m)s.', f=rec.field_id.name,
                                        m=TARGET_MODELS[rec.target]))
            if rec.field_id.ttype not in SUPPORTED_TYPES:
                raise ValidationError(_('Fields of type %s cannot be filled from Shopify.', rec.field_id.ttype))

    @staticmethod
    def read_path(node, path):
        """Value at ``path`` in a Shopify node, or None."""
        path = (path or '').strip()
        if path.startswith('metafield:'):
            key = path.split(':', 1)[1].strip()
            for mf in ((node.get('metafields') or {}).get('nodes') or []):
                if f"{mf.get('namespace')}.{mf.get('key')}" == key:
                    return mf.get('value')
            return None
        value = node
        for part in path.split('.'):
            if value is None:
                return None
            if isinstance(value, list):
                # list of {key, value} pairs (custom attributes, properties)
                found = [i.get('value') for i in value if isinstance(i, dict) and i.get('key') == part]
                value = found[0] if found else None
                continue
            if isinstance(value, dict):
                if 'nodes' in value and part not in value:
                    value = value.get('nodes')
                    found = [i.get('value') for i in value if isinstance(i, dict) and i.get('key') == part]
                    value = found[0] if found else None
                    continue
                value = value.get(part)
            else:
                return None
        if isinstance(value, dict):
            money = value.get('shopMoney') or value
            if 'amount' in money:
                return money.get('amount')
        if isinstance(value, list):
            return ', '.join(str(v) for v in value)
        return value

    def _convert(self, value):
        ttype = self.field_id.ttype
        if value is None or value == '':
            return None
        try:
            if ttype in ('integer',):
                return int(float(value))
            if ttype in ('float', 'monetary'):
                return float(value)
            if ttype == 'boolean':
                return str(value).strip().lower() in ('1', 'true', 'yes', 'y', 'on')
            if ttype == 'date':
                return fields.Date.to_date(str(value)[:10])
            if ttype == 'datetime':
                return fields.Datetime.to_datetime(str(value).replace('T', ' ').replace('Z', '')[:19])
            if ttype == 'selection':
                record_field = self.env[self.field_id.model]._fields[self.field_id.name]
                keys = [k for k, _label in record_field._description_selection(self.env)]
                return value if value in keys else None
        except (TypeError, ValueError):
            return None
        return value if isinstance(value, str) else json.dumps(value) if isinstance(value, (dict, list)) else str(value)

    @api.model
    def apply(self, store, target, record, node):
        """Write the mapped values on ``record``. Returns the list of field names written."""
        written = []
        for rule in self.search([('store_id', '=', store.id), ('target', '=', target)]):
            value = rule._convert(self.read_path(node, rule.source))
            if value is None:
                continue
            fname = rule.field_id.name
            if rule.only_when_empty and record[fname]:
                continue
            try:
                record.write({fname: value})
                written.append(fname)
            except (ValueError, ValidationError) as exc:
                _logger.info('Shopify field mapping %s -> %s skipped: %s', rule.source, fname, exc)
        return written
