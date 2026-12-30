"""The preview of one document, and the documents it is linked to."""
from odoo import _, api, models

from . import presentation, stock_card

PREVIEW_LINES = 4
DATE_FIELDS = ('invoice_date', 'date_order', 'scheduled_date', 'date_done', 'create_date')
REPORTS = {
    'sale.order': 'sale.action_report_saleorder',
    'account.move': 'account.account_invoices',
    'stock.picking': 'stock.action_report_delivery',
    'purchase.order': 'purchase.action_report_purchase_order',
}
# Lines of a document: (field with the lines, field with the quantity).
LINE_FIELDS = {
    'sale.order': ('order_line', 'product_uom_qty'),
    'purchase.order': ('order_line', 'product_qty'),
    'account.move': ('invoice_line_ids', 'quantity'),
}
# The unit of a line goes by other names in other versions of Odoo.
UNIT_FIELDS = ('product_uom_id', 'product_uom', 'uom_id')


class GlobalSearchManagerPreview(models.AbstractModel):
    _inherit = 'global.search.manager'

    # -- Preview -----------------------------------------------------------------

    @api.model
    def _preview_labels(self, record):
        """(label of the open button, role of the person responsible, symbol)."""
        name = record._name
        if name == 'sale.order':
            return _('Open Sales Order'), _('Salesperson'), 'fa-shopping-cart'
        if name == 'purchase.order':
            return _('Open Purchase Order'), _('Buyer'), 'fa-shopping-bag'
        if name == 'account.move':
            if record.is_sale_document(include_receipts=True):
                return _('Open Invoice'), _('Salesperson'), 'fa-file-text-o'
            if record.is_purchase_document(include_receipts=True):
                return _('Open Bill'), _('Buyer'), 'fa-file-text-o'
            return _('Open Journal Entry'), _('Responsible'), 'fa-file-text-o'
        if name == 'stock.picking':
            is_delivery = record.picking_type_id.code == 'outgoing'
            return _('Open Delivery') if is_delivery else _('Open Transfer'), _('Responsible'), 'fa-truck'
        if name == 'mrp.production':
            return _('Open Manufacturing Order'), _('Responsible'), 'fa-cogs'
        return _('Open Record'), _('Responsible'), 'fa-file-text-o'

    @api.model
    def _preview_date(self, record):
        """The date of the document in the company's format."""
        day = next((record[name] for name in DATE_FIELDS if self._is_readable(record, name) and record[name]), None)
        return presentation.company_date(self.env, day)

    @api.model
    def _preview_person(self, record):
        for name in ('user_id', 'invoice_user_id', 'create_uid'):
            # A log may keep the bare number of a user.
            if (
                self._is_readable(record, name) and record._fields[name].type == 'many2one' and record[name]
            ):
                return record[name].display_name
        return ''

    @api.model
    def _preview_lines(self, record, currency):
        """(first lines, number of lines) of a document."""
        if record._name == 'stock.picking':
            if not self._is_readable(record, 'move_ids'):
                return [], 0
            moves = record.move_ids
            states = dict(moves._fields['state']._description_selection(self.env))
            return [{
                'product_name': move.product_id.display_name,
                'qty': '%g / %g' % (move.quantity, move.product_uom_qty),
                'price_unit': '',
                'price_subtotal': states.get(move.state, ''),
            } for move in moves[:PREVIEW_LINES]], len(moves)
        if record._name not in LINE_FIELDS:
            return [], 0
        lines_field, quantity_field = LINE_FIELDS[record._name]
        if not self._is_readable(record, lines_field):
            return [], 0
        # Sections and notes are no lines. Accounting calls a real one "product".
        lines = record[lines_field].filtered(lambda line: line.display_type in (False, 'product'))
        unit_field = next((name for name in UNIT_FIELDS if name in lines._fields), None)
        return [{
            'product_name': line.product_id.display_name or line.name or '',
            'qty': ('%g %s' % (line[quantity_field], line[unit_field].name or '' if unit_field else '')).strip(),
            'price_unit': self._format_currency(currency, line.price_unit),
            'price_subtotal': self._format_currency(currency, line.price_subtotal),
        } for line in lines[:PREVIEW_LINES]], len(lines)

    @api.model
    def _preview_reference(self, record, model_label):
        name = record['name'] if self._is_readable(record, 'name') else record.display_name
        if name and isinstance(name, str) and name not in ('/', '/ (draft)'):
            return name
        if self._is_readable(record, 'ref') and isinstance(record['ref'], str) and record['ref']:
            return record['ref']
        return record.display_name if 'name' not in record._fields else _('Draft %s', model_label)

    @api.model
    def _preview_actions(self, record):
        """What can be done from the preview. Actions are described, not executed:
        opening a preview must not run business methods. The browser calls ``method``
        when the user clicks."""
        context = {'active_model': record._name, 'active_ids': record.ids, 'active_id': record.id}
        actions = []
        report = record._name in REPORTS and self.env.ref(REPORTS[record._name], raise_if_not_found=False)
        if report:
            actions.append({
                'id': 'print_pdf',
                'label': _('Print PDF'),
                'icon': 'fa-print',
                'action': {
                    'type': 'ir.actions.report',
                    'name': report.name,
                    'report_name': report.report_name,
                    'report_type': 'qweb-pdf',
                    'context': context,
                },
            })
        if not self._model_has_access(record._name, 'write'):
            return actions
        workflow = []
        if record._name == 'sale.order' and record.state != 'cancel':
            workflow.append(('send_email', _('Send Email'), 'fa-envelope', 'action_quotation_send'))
            if record.invoice_status == 'to invoice':
                workflow.append(('create_invoice', _('Create Invoice'), 'fa-file-text-o', {
                    'type': 'ir.actions.act_window',
                    'name': _('Create Invoice'),
                    'res_model': 'sale.advance.payment.inv',
                    'views': [[False, 'form']],
                    'target': 'new',
                    'context': context,
                }))
        elif record._name == 'account.move' and record.state == 'posted':
            if record.is_sale_document():
                workflow.append(('send_email', _('Send'), 'fa-envelope', 'action_send_and_print'))
            if record.is_invoice() and record.payment_state in ('not_paid', 'partial'):
                workflow.append((
                    'register_payment', _('Register Payment'), 'fa-money', 'action_register_payment'))
        elif record._name == 'purchase.order' and record.state != 'cancel':
            workflow.append(('send_email', _('Send Email'), 'fa-envelope', 'action_rfq_send'))
            if record.invoice_status == 'to invoice':
                workflow.append(('create_bill', _('Create Bill'), 'fa-file-text-o', 'action_create_invoice'))
        for action_id, label, icon, action in workflow:
            if isinstance(action, dict):
                actions.append({'id': action_id, 'label': label, 'icon': icon, 'action': action})
            elif hasattr(record, action):
                actions.append({'id': action_id, 'label': label, 'icon': icon, 'method': action})
        return actions

    @api.model
    def _previewable_models(self):
        """The kinds of records the search shows: those of its providers, those with
        a card, and those the flow of a document leads to. The browser names the
        model of a preview, and no other model is read for it."""
        names = {provider._get_target_model() for provider in self._get_registered_providers()}
        names |= stock_card.CARD_MODELS
        for source, rules in self.env['global.relationship.engine']._get_relationship_rules().items():
            names.add(source)
            names.update(rule['target_model'] for rule in rules)
        return names

    @api.model
    def get_document_details(self, res_model, res_id):
        """The preview of one document, or None when the user may not open it."""
        if not res_id or res_model not in self._previewable_models() or not self._model_has_access(res_model):
            return None
        record = self._only_readable(self.env[res_model].browse(res_id))
        if not record:
            return None

        def label_of(name):
            return presentation.selection_label(record, name) if self._is_readable(record, name) and record[name] else ''

        open_label, role, icon = self._preview_labels(record)
        model_label = presentation.document_type(record, record._description)
        status_label, status_tone = presentation.record_status(record)
        currency = next((
            record[name] for name in ('currency_id', 'company_currency_id')
            if self._is_readable(record, name) and record[name]), self.env.company.currency_id)
        amount = ''
        if self._is_readable(record, 'amount_total'):
            amount = self._format_currency(currency, record.amount_total)
        elif res_model == 'stock.picking' and self._is_readable(record, 'move_ids'):
            count = len(record.move_ids)
            amount = _('1 item') if count == 1 else _('%s items', count)
        partner = (
            record['partner_id'] if self._is_readable(record, 'partner_id')
            and record._fields['partner_id'].type == 'many2one' else None)
        detail = {
            'model': res_model,
            'id': record.id,
            'reference': self._preview_reference(record, model_label),
            'model_label': model_label,
            'move_type': record.move_type if res_model == 'account.move' else '',
            'open_action_label': open_label,
            'icon': icon,
            'module_icon': presentation.app_icon(self.env, res_model),
            'partner_name': partner.display_name if partner else '',
            'date_formatted': self._preview_date(record),
            'salesperson_name': self._preview_person(record),
            'salesperson_role': role,
            'status_label': status_label,
            'status_tone': status_tone,
            'amount_total': amount,
            'delivery_status': label_of('delivery_status'),
            'billing_status': label_of('invoice_status'),
            'facts': [],
            'related_documents': [],
            'quick_actions': self._preview_actions(record),
            'action': {
                'type': 'ir.actions.act_window',
                'res_model': res_model,
                'res_id': record.id,
                'views': [[False, 'form']],
                'target': 'current',
            },
        }
        if res_model in stock_card.CARD_MODELS:
            goods = self.env['global.search.stock.card']._details(record)
            detail.update(
                facts=goods['facts'], related_documents=goods['related_documents'],
                line_items=goods['lines'], total_lines=goods['line_count'],
                partner_name='', date_formatted='', salesperson_name='')
            if res_model == 'product.product' and self._is_readable(record, 'default_code') and record.default_code:
                detail.update(reference=record.default_code, partner_name=record.name)
        else:
            detail['line_items'], detail['total_lines'] = self._preview_lines(record, currency)
        return detail

    # -- Flow --------------------------------------------------------------------

    @api.model
    def get_document_chain(self, res_model, res_id):
        """The documents that belong to a record: its orders, deliveries, invoices
        and payments, as far as the user may open them."""
        record = None
        if res_model in self._previewable_models() and self._model_has_access(res_model):
            record = self._only_readable(self.env[res_model].browse(res_id))
        if not record:
            # The same answer for a record that is not there: which it is, is no
            # business of someone without access.
            return {
                'success': False, 'error': _("This record does not exist, or you cannot open it."),
                'nodes': [], 'edges': [], 'stages': [],
            }
        return self.env['global.relationship.engine']._build_chain_graph(record)
