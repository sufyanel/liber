import logging
import math
import uuid

from odoo import _, api, fields, models

from ..lib import queries as Q
from ..lib.client import ShopifyError

_logger = logging.getLogger(__name__)

CHUNK = 100


def _chunks(items, size):
    for i in range(0, len(items), size):
        yield items[i:i + size]


class ShopifyStockExport(models.AbstractModel):
    _name = 'shopify.stock.export'
    _description = 'Shopify stock export'

    def _locations(self, store):
        return store.location_ids.filtered(lambda l: l.export_stock and l.stock_location_id and l.shopify_active)

    def _bindings(self, store, variant_bindings=None):
        domain = [('store_id', '=', store.id), ('tracked', '=', True), ('inventory_item_id', '!=', False),
                  ('product_id.is_storable', '=', True), ('product_id.product_tmpl_id.shopify_no_stock', '=', False)]
        if variant_bindings is not None:
            domain.append(('id', 'in', variant_bindings.ids))
        return self.env['shopify.variant.binding'].search(domain)

    def _odoo_quantities(self, location, products):
        products = products.with_context(location=location.stock_location_id.id)
        # quantities are computed without stored dependencies: read them fresh every time
        products.invalidate_recordset(['qty_available', 'free_qty', 'virtual_available'])
        source = location.store_id.stock_source
        out = {}
        for p in products:
            offered = {'free': p.free_qty, 'on_hand': p.qty_available, 'forecast': p.virtual_available}[source]
            out[p.id] = (p.qty_available, offered)
        return out

    def _offer(self, store, location, qty):
        """Quantity Shopify may sell: Odoo quantity minus the buffers, never below zero."""
        return max(0, int(math.floor(qty - (store.stock_buffer or 0.0) - (location.buffer or 0.0) + 1e-6)))

    def _shopify_levels(self, client, location, item_ids):
        """{inventory item id: (available, on hand) or None if not stocked there}"""
        levels = {}
        for chunk in _chunks(item_ids, CHUNK):
            data = client.execute(Q.INVENTORY_LEVELS, {'ids': chunk, 'locationId': location.shopify_id})
            for node in data.get('nodes') or []:
                if not node:
                    continue
                level = node.get('inventoryLevel')
                if not level:
                    levels[node['id']] = None
                    continue
                qty = {q['name']: q.get('quantity') or 0 for q in level.get('quantities') or []}
                levels[node['id']] = (qty.get('available', 0), qty.get('on_hand', 0))
        return levels

    def _row(self, store, location, vb, rows):
        row = rows.get((location.id, vb.id))
        if not row:
            row = self.env['shopify.stock.level'].create(
                {'store_id': store.id, 'location_id': location.id, 'variant_binding_id': vb.id})
            rows[(location.id, vb.id)] = row
        return row

    def _existing_rows(self, store):
        rows = self.env['shopify.stock.level'].search([('store_id', '=', store.id)])
        return {(r.location_id.id, r.variant_binding_id.id): r for r in rows}

    @api.model
    def export_store(self, store, variant_bindings=None, force=False):
        """Send Odoo free quantities to Shopify. Only changed quantities unless ``force``."""
        store.ensure_one()
        client = store._client()
        bindings = self._bindings(store, variant_bindings)
        rows = self._existing_rows(store)
        sent = 0
        now = fields.Datetime.now()
        for location in self._locations(store):
            odoo_qty = self._odoo_quantities(location, bindings.product_id)
            todo = []
            for vb in bindings:
                on_hand, free = odoo_qty.get(vb.product_id.id, (0.0, 0.0))
                qty = self._offer(store, location, free)
                row = rows.get((location.id, vb.id))
                if row and not force and row.last_sent_at and int(row.last_sent_qty) == qty:
                    continue
                todo.append((vb, qty, on_hand, free))
            if not todo:
                continue
            sent += self._send(client, store, location, todo, rows, now)
        store.last_stock_sync = now
        return sent

    def _send(self, client, store, location, todo, rows, now, retry_stale=True):
        levels = self._shopify_levels(client, location, [vb.inventory_item_id for vb, *_rest in todo])
        quantities = []
        ready = []
        for vb, qty, on_hand, free in todo:
            row = self._row(store, location, vb, rows)
            level = levels.get(vb.inventory_item_id)
            if level is None:
                row.write({'odoo_on_hand': on_hand, 'odoo_free': free,
                           'note': _('Not stocked at this location in Shopify')})
                continue
            row.write({'odoo_on_hand': on_hand, 'odoo_free': free, 'note': False})
            if level[0] == qty:
                row.write({'last_sent_qty': qty, 'last_sent_at': now, 'shopify_available': qty,
                           'shopify_on_hand': level[1], 'checked_at': now})
                continue
            quantities.append({'inventoryItemId': vb.inventory_item_id, 'locationId': location.shopify_id,
                               'quantity': qty, 'changeFromQuantity': level[0]})
            ready.append((row, qty, level[1]))
        sent = 0
        for chunk_index, chunk in enumerate(_chunks(quantities, 250)):
            rows_chunk = ready[chunk_index * 250:(chunk_index + 1) * 250]
            variables = {
                'input': {'name': 'available', 'reason': 'correction',
                          'referenceDocumentUri': f'odoo://shopify-stock/{store.id}', 'quantities': chunk},
                'key': str(uuid.uuid4()),
            }
            try:
                client.mutate(Q.INVENTORY_SET, variables, 'inventorySetQuantities')
            except ShopifyError as exc:
                if exc.kind == 'stale_quantity' and retry_stale:
                    _logger.info('Shopify %s: stock changed while sending, reading again', store.domain)
                    stale = [(r.variant_binding_id, q, r.odoo_on_hand, r.odoo_free) for r, q, _h in rows_chunk]
                    sent += self._send(client, store, location, stale, rows, now, retry_stale=False)
                    continue
                raise
            for row, qty, shop_on_hand in rows_chunk:
                row.write({'last_sent_qty': qty, 'last_sent_at': now, 'shopify_available': qty,
                           'shopify_on_hand': shop_on_hand, 'checked_at': now})
            sent += len(chunk)
        return sent

    @api.model
    def refresh_comparison(self, store):
        """Read Shopify quantities next to Odoo quantities, without changing anything."""
        store.ensure_one()
        client = store._client()
        bindings = self._bindings(store)
        rows = self._existing_rows(store)
        now = fields.Datetime.now()
        for location in self._locations(store):
            odoo_qty = self._odoo_quantities(location, bindings.product_id)
            levels = self._shopify_levels(client, location, bindings.mapped('inventory_item_id'))
            for vb in bindings:
                on_hand, free = odoo_qty.get(vb.product_id.id, (0.0, 0.0))
                level = levels.get(vb.inventory_item_id)
                row = self._row(store, location, vb, rows)
                row.write({
                    'odoo_on_hand': on_hand, 'odoo_free': free,
                    'shopify_available': level[0] if level else 0, 'shopify_on_hand': level[1] if level else 0,
                    'checked_at': now,
                    'note': False if level else _('Not stocked at this location in Shopify'),
                })
        return True

    @api.model
    def import_from_shopify(self, store):
        """Set Odoo stock to the Shopify available quantity, for the first go-live.

        Uses inventory adjustments, so every change is traceable in Inventory > Moves history.
        """
        store.ensure_one()
        client = store._client()
        bindings = self.env['shopify.variant.binding'].search([
            ('store_id', '=', store.id), ('tracked', '=', True), ('inventory_item_id', '!=', False),
            ('product_id.is_storable', '=', True)])
        Quant = self.env['stock.quant'].with_context(inventory_mode=True)
        changed = set()
        for location in self._locations(store):
            levels = self._shopify_levels(client, location, bindings.mapped('inventory_item_id'))
            for vb in bindings:
                level = levels.get(vb.inventory_item_id)
                if level is None:
                    continue
                product = vb.product_id.with_context(location=location.stock_location_id.id)
                product.invalidate_recordset(['qty_available'])
                if abs(product.qty_available - level[0]) < 0.0001:
                    continue
                quant = Quant.search([('product_id', '=', vb.product_id.id),
                                      ('location_id', '=', location.stock_location_id.id)], limit=1)
                if quant:
                    quant.inventory_quantity = level[0]
                else:
                    quant = Quant.create({'product_id': vb.product_id.id, 'location_id': location.stock_location_id.id,
                                          'inventory_quantity': level[0]})
                quant.action_apply_inventory()
                changed.add(vb.product_id.id)
        return len(changed)
