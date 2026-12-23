from collections import defaultdict

from odoo import _, api, models

from ..lib import queries as Q
from .shopify_job import JobError

OPEN_STATES = {'OPEN', 'IN_PROGRESS', 'SCHEDULED'}


class ShopifyFulfillmentExport(models.AbstractModel):
    _name = 'shopify.fulfillment.export'
    _description = 'Shopify shipment export'

    @api.model
    def queue_pickings(self, pickings, force=False):
        if self.env.context.get('shopify_skip_fulfillment'):
            return self.env['shopify.job']
        Job = self.env['shopify.job']
        jobs = Job
        for picking in pickings:
            order = picking.sale_id
            if not (order.shopify_store_id and order.shopify_order_id) or not order.shopify_store_id.export_fulfillment:
                continue
            if picking.picking_type_code != 'outgoing' or picking.state != 'done':
                continue
            if picking.shopify_fulfillment_state in ('sent', 'skipped') and not force:
                continue
            job = Job.enqueue(order.shopify_store_id, 'fulfillment',
                              f'{order.shopify_order_id}#picking{picking.id}',
                              reference=f'{order.shopify_order_name} {picking.name}', priority=5)
            job.link_record(picking)
            picking.shopify_fulfillment_state = 'queued'
            jobs |= job
        if jobs:
            Job._trigger_worker()
        return jobs

    @api.model
    def _process_job(self, job):
        picking = self.env['stock.picking'].browse(job.res_id).exists()
        if not picking:
            return _('The delivery no longer exists.')
        if picking.shopify_fulfillment_state == 'sent':
            return _('Already sent.')
        order = picking.sale_id
        store = job.store_id
        wanted = defaultdict(float)
        for move in picking.move_ids.filtered(lambda m: m.state == 'done'):
            line_id = move.sale_line_id.shopify_line_id
            if line_id:
                qty = move.uom_id._compute_quantity(move.quantity, move.sale_line_id.product_uom_id)
                wanted[line_id] += qty
        if not wanted:
            picking.shopify_fulfillment_state = 'skipped'
            return _('No Shopify lines in this delivery.')

        client = store._client()
        data = client.execute(Q.FULFILLMENT_ORDERS, {'id': order.shopify_order_id})
        fulfillment_orders = ((data.get('order') or {}).get('fulfillmentOrders') or {}).get('nodes') or []
        by_fo = []
        for fo in fulfillment_orders:
            if fo.get('status') not in OPEN_STATES:
                continue
            items = []
            for fol in (fo.get('lineItems') or {}).get('nodes') or []:
                line_id = (fol.get('lineItem') or {}).get('id')
                remaining = fol.get('remainingQuantity') or 0
                need = int(round(wanted.get(line_id, 0)))
                take = min(remaining, need)
                if take > 0:
                    items.append({'id': fol['id'], 'quantity': take})
                    wanted[line_id] -= take
            if items:
                by_fo.append({'fulfillmentOrderId': fo['id'], 'fulfillmentOrderLineItems': items})
        if not by_fo:
            picking.shopify_fulfillment_state = 'skipped'
            return _('Nothing left to fulfil in Shopify for this order.')

        fulfillment = {'lineItemsByFulfillmentOrder': by_fo, 'notifyCustomer': bool(store.notify_customer)}
        tracking = self._tracking(picking)
        if tracking:
            fulfillment['trackingInfo'] = tracking
        result = client.mutate(Q.FULFILLMENT_CREATE, {'fulfillment': fulfillment}, 'fulfillmentCreate')
        fulfillment_id = (result.get('fulfillment') or {}).get('id')
        if not fulfillment_id:
            raise JobError(_('Shopify did not return a fulfilment.'), kind='rejected', retry=True)
        picking.write({'shopify_fulfillment_id': fulfillment_id, 'shopify_fulfillment_state': 'sent'})
        left = {k: v for k, v in wanted.items() if v > 0.0001}
        note = _('Shipment sent to Shopify')
        if left:
            note += _(' (%s units were already fulfilled there)', int(sum(left.values())))
        picking.message_post(body=note)
        return note

    def _tracking(self, picking):
        number = picking.carrier_tracking_ref
        if not number:
            return None
        info = {'number': number}
        if picking.carrier_id:
            info['company'] = picking.carrier_id.name
        url = picking.carrier_tracking_url if 'carrier_tracking_url' in picking._fields else False
        if url:
            info['url'] = url
        return info
