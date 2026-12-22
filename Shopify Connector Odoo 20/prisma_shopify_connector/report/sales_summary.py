from collections import defaultdict

from odoo import api, fields, models


class ReportSalesSummary(models.AbstractModel):
    _name = 'report.prisma_shopify_connector.report_sales_summary'
    _description = 'Shopify sales summary'

    @api.model
    def _get_report_values(self, docids, data=None):
        data = data or {}
        stores = self.env['shopify.store'].browse(data.get('store_ids') or []).exists() \
            or self.env['shopify.store'].search([])
        date_from = fields.Date.to_date(data.get('date_from')) or fields.Date.today().replace(day=1)
        date_to = fields.Date.to_date(data.get('date_to')) or fields.Date.today()
        start = fields.Datetime.to_datetime(date_from)
        end = fields.Datetime.to_datetime(date_to).replace(hour=23, minute=59, second=59)
        blocks = []
        for store in stores:
            orders = self.env['sale.order'].search([
                ('shopify_store_id', '=', store.id), ('state', '=', 'sale'),
                ('date_order', '>=', start), ('date_order', '<=', end)])
            lines = orders.order_line
            shipping = sum(lines.filtered(lambda l: l.product_id == store.shipping_product_id or l.is_delivery).mapped('price_subtotal'))
            discounts = sum(lines.filtered(lambda l: l.product_id == store.discount_product_id).mapped('price_subtotal'))
            tips = sum(lines.filtered(lambda l: l.product_id == store.tip_product_id).mapped('price_subtotal'))
            products = sum(lines.filtered('shopify_line_id').mapped('price_subtotal'))
            refunds = self.env['account.move'].search([
                ('move_type', '=', 'out_refund'), ('state', '=', 'posted'), ('shopify_refund_id', '!=', False),
                ('invoice_date', '>=', date_from), ('invoice_date', '<=', date_to),
                ('line_ids.sale_line_ids.order_id.shopify_store_id', '=', store.id)])
            by_gateway = defaultdict(lambda: [0, 0.0])
            for order in orders:
                by_gateway[order.shopify_gateway or '-'][0] += 1
                by_gateway[order.shopify_gateway or '-'][1] += order.amount_total
            top = defaultdict(lambda: [0.0, 0.0])
            for line in lines.filtered('shopify_line_id'):
                top[line.product_id.display_name][0] += line.product_uom_qty
                top[line.product_id.display_name][1] += line.price_subtotal
            payouts = self.env['shopify.payout'].search([('store_id', '=', store.id), ('date', '>=', date_from),
                                                         ('date', '<=', date_to)])
            blocks.append({
                'store': store,
                'currency': store.company_id.currency_id,
                'count': len(orders),
                'products': products,
                'discounts': discounts,
                'shipping': shipping,
                'tips': tips,
                'untaxed': sum(orders.mapped('amount_untaxed')),
                'tax': sum(orders.mapped('amount_tax')),
                'total': sum(orders.mapped('amount_total')),
                'average': sum(orders.mapped('amount_total')) / len(orders) if orders else 0.0,
                'refund_count': len(refunds),
                'refunds': sum(refunds.mapped('amount_total')),
                'net': sum(orders.mapped('amount_total')) - sum(refunds.mapped('amount_total')),
                'gateways': sorted(by_gateway.items(), key=lambda i: -i[1][1]),
                'top': sorted(top.items(), key=lambda i: -i[1][1])[:10],
                'payout_total': sum(payouts.mapped('amount')),
                'payout_fees': sum(payouts.mapped('fees')),
                'payout_count': len(payouts),
            })
        return {'doc_ids': stores.ids, 'doc_model': 'shopify.store', 'docs': stores, 'blocks': blocks,
                'date_from': date_from, 'date_to': date_to, 'company': self.env.company}
