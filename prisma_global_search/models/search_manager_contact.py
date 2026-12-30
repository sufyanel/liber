"""The card of a contact: totals, open amounts and latest documents."""
import logging

import psycopg2

from odoo import _, api, fields, models

from . import presentation

_logger = logging.getLogger(__name__)

# The day of a document on the card of a contact.
DOCUMENT_DATES = {
    'sale.order': 'date_order', 'account.move': 'invoice_date', 'purchase.order': 'date_order',
    'stock.picking': 'scheduled_date', 'account.payment': 'date',
}


class GlobalSearchManagerContact(models.AbstractModel):
    _inherit = 'global.search.manager'

    @api.model
    def _partner_focus_in_time(self, parsed_query, company_ids, outcome, deadline, notices, period=None):
        """The contact card, within the deadline of the search. The contact is in
        the results anyway: without its card the search is still a good answer."""
        no_match = {'has_match': False, 'is_unique': False, 'partner': None, 'disambiguation': []}
        if not any(c['record']._name == 'res.partner' for c in outcome['candidates']):
            return no_match
        try:
            with self._bounded_query(deadline):
                return self._resolve_partner_focus(
                    parsed_query, company_ids, candidates=outcome['candidates'], deadline=deadline,
                    period=period)
        except (TimeoutError, psycopg2.errors.QueryCanceled):
            _logger.warning("Global Search contact summary timed out")
            notices.append({
                'type': 'incomplete',
                'text': _("The contact summary took too long and was left out."),
            })
        except Exception as exc:  # noqa: BLE001 see above
            _logger.warning("Global Search contact summary failed category=%s", type(exc).__name__)
        return no_match

    @api.model
    def _resolve_partner_focus(self, parsed_query, company_ids, candidates=None, deadline=None, period=None):
        """
        Decide whether the search is about a contact: one clear contact gets the
        profile card, several get a short pick list.
        """
        no_match = {'has_match': False, 'is_unique': False, 'partner': None, 'disambiguation': []}
        explicit = parsed_query.get('target_model') == 'res.partner'
        if parsed_query.get('target_model') and not explicit:
            return no_match
        ranked = sorted(
            (c for c in candidates or [] if c['record']._name == 'res.partner'
             and c.get('match_tier', 4) in (1, 3)),
            key=lambda c: -c.get('base_score', 0),
        )
        if not ranked:
            return no_match
        exact = [c for c in ranked if c['match_tier'] == 1]
        chosen = None
        if len(ranked) == 1:
            chosen = ranked[0]
        elif len(exact) == 1:
            chosen = exact[0]
        elif explicit:
            chosen = ranked[0]
        if chosen:
            # An exact hit elsewhere (a document number, a SKU) is what was asked for.
            if not explicit and chosen['match_tier'] != 1 and any(
                c.get('match_tier') == 1 for c in candidates
            ):
                return no_match
            data = self._partner_gateway(chosen['record'].id, deadline, period)
            return dict(no_match, has_match=bool(data), is_unique=bool(data), partner=data)

        return dict(no_match, has_match=True, disambiguation=[{
            'id': p.id,
            'name': p.name,
            'display_name': p.display_name or p.name,
            'email': p.email or '',
            'phone': p.phone or '',
            'avatar_url': f"/web/image/res.partner/{p.id}/avatar_128",
            'city': p.city or '',
            'country': p.country_id.name or '',
            'is_company': p.is_company,
            'parent_name': p.parent_id.name or '',
            'action': {
                'type': 'ir.actions.act_window',
                'res_model': 'res.partner',
                'res_id': p.id,
                'views': [[False, 'form']],
                'target': 'current',
            },
        } for p in (c['record'] for c in ranked[:6])])

    @api.model
    def _sum_in_company_currency(self, model_name, domain, amount_field):
        """(record count, total) with every currency converted to the company's.
        Aggregates in SQL: a customer with 50,000 orders costs one query."""
        Model = self.env[model_name]
        company = self.env.company
        today = fields.Date.context_today(self)
        count, total = 0, 0.0
        if amount_field.endswith('_signed') or amount_field == 'amount_residual':
            groups = [
                (owner.currency_id, number, amount) for owner, number, amount
                in Model._read_group(domain, ['company_id'], ['__count', '%s:sum' % amount_field])
            ]
        else:
            groups = Model._read_group(domain, ['currency_id'], ['__count', '%s:sum' % amount_field])
        for currency, number, amount in groups:
            count += number
            amount = amount or 0.0
            if currency and currency != company.currency_id:
                amount = currency._convert(amount, company.currency_id, company, today)
            total += amount
        return count, total

    @api.model
    def _partner_gateway(self, partner_id, deadline=None, period=None):
        """
        Operational totals and shortcuts for the contact profile card. Figures
        cover the contact and its child contacts, as Odoo's own buttons do, in
        the active company's currency. A period limits the documents; what is due
        and overdue is always as of today.
        """
        partner = self.env['res.partner'].browse(partner_id)
        if not self._only_readable(partner):
            return None

        company_ids = self.env.context.get('allowed_company_ids') or [self.env.company.id]
        currency = self.env.company.currency_id
        base_domain = [('partner_id', 'child_of', partner.id), ('company_id', 'in', company_ids)]
        counts = {'quotations': 0, 'sale_orders': 0, 'invoices': 0, 'vendor_bills': 0, 'deliveries': 0, 'purchases': 0}
        values = dict.fromkeys(
            ('sale_orders', 'invoices', 'vendor_bills', 'purchases', 'overdue', 'total_due'),
            self._format_currency(currency, 0.0),
        )
        actions = {}

        def window(name, model_name, domain, views=('list', 'form'), **extra):
            return dict({
                'type': 'ir.actions.act_window',
                'name': name,
                'res_model': model_name,
                'views': [[False, view] for view in views],
                'domain': domain,
                'target': 'current',
            }, **extra)

        sections = [
            ('quotations', _('Quotations'), 'sale.order', [('state', 'in', ['draft', 'sent'])], None),
            ('sale_orders', _('Sales Orders'), 'sale.order', [('state', '=', 'sale')], 'amount_total'),
            ('invoices', _('Customer Invoices'), 'account.move',
             [('move_type', 'in', ['out_invoice', 'out_refund']), ('state', '=', 'posted')], 'amount_total_signed'),
            ('vendor_bills', _('Vendor Bills'), 'account.move',
             [('move_type', 'in', ['in_invoice', 'in_refund']), ('state', '=', 'posted')], 'amount_total_signed'),
            ('purchases', _('Purchase Orders'), 'purchase.order', [('state', '=', 'purchase')], 'amount_total'),
            ('deliveries', _('Open Deliveries'), 'stock.picking',
             [('picking_type_code', '=', 'outgoing'), ('state', 'not in', ['done', 'cancel'])], None),
            ('payments', _('Payments'), 'account.payment', [('state', 'not in', ['canceled', 'rejected'])], None),
        ]
        for key, label, model_name, extra_domain, amount_field in sections:
            if not self._model_has_access(model_name):
                continue
            self._keep_deadline(deadline)
            domain = base_domain + extra_domain + self._documents_of(model_name, period)
            if amount_field:
                counts[key], total = self._sum_in_company_currency(model_name, domain, amount_field)
                # Bills are negative in signed company currency; show what was billed.
                values[key] = self._format_currency(currency, -total if key == 'vendor_bills' else total)
            else:
                counts[key] = self.env[model_name].search_count(domain)
            actions[key] = window(label, model_name, domain)

        overdue_amount = total_due = 0.0
        partner_ledger_action = None
        if self._model_has_access('account.move.line'):
            open_domain = base_domain + [('parent_state', '=', 'posted'), ('reconciled', '=', False)]
            receivable = open_domain + [('account_id.account_type', '=', 'asset_receivable')]
            self._keep_deadline(deadline)
            _count, total_due = self._sum_in_company_currency('account.move.line', receivable, 'amount_residual')
            self._keep_deadline(deadline)
            _count, overdue_amount = self._sum_in_company_currency(
                'account.move.line',
                receivable + [('date_maturity', '<', fields.Date.context_today(self))], 'amount_residual')
            values['overdue'] = self._format_currency(currency, max(0.0, overdue_amount))
            values['total_due'] = self._format_currency(currency, total_due)
            partner_ledger_action = window(
                _('Open Receivables and Payables'), 'account.move.line',
                open_domain + [('account_id.account_type', 'in', ['asset_receivable', 'liability_payable'])])

        self._keep_deadline(deadline)
        contact_domain = [('parent_id', '=', partner.id)]
        counts['contacts'] = partner.search_count(contact_domain)
        actions['contacts'] = window(
            _('Contacts'), 'res.partner', contact_domain, views=('kanban', 'list', 'form'))

        location = [partner.city, partner.state_id.name, partner.country_id.name]
        tags = [{'id': c.id, 'name': c.name} for c in partner.category_id]
        return {
            'id': partner.id,
            'name': partner.name,
            'display_name': partner.display_name or partner.name,
            'email': partner.email or '',
            'phone': partner.phone or '',
            'mobile': partner._fields.get('mobile') and partner.mobile or '',
            'location': ', '.join(filter(None, location)),
            'is_company': partner.is_company,
            'tags': tags,
            'parent_name': partner.parent_id.name or '',
            'child_contacts': [{
                'id': child.id,
                'name': child.name,
                'function': child.function or '',
                'email': child.email or '',
                'phone': child.phone or '',
                'type': child.type or 'contact',
            } for child in partner.search(contact_domain, limit=6)],
            'is_customer': getattr(partner, 'customer_rank', 0) > 0,
            'is_supplier': getattr(partner, 'supplier_rank', 0) > 0,
            'avatar_url': f"/web/image/res.partner/{partner.id}/avatar_128",
            'counts': counts,
            'values': values,
            'overdue_amount': overdue_amount,
            'has_overdue': overdue_amount > 0,
            'has_due': total_due > 0,
            'partner_ledger_action': partner_ledger_action,
            'shortcuts': actions,
            'recent_documents': self._partner_recent_documents(
                base_domain, deadline=deadline, period=period),
            'action': {
                'type': 'ir.actions.act_window',
                'name': _('Contacts'),
                'res_model': 'res.partner',
                'res_id': partner.id,
                'views': [[False, 'form']],
                'target': 'current',
            },
        }

    @api.model
    def _documents_of(self, model_name, period):
        return self.env['global.search.period']._day_domain(
            model_name, DOCUMENT_DATES[model_name], *period) if period else []

    @api.model
    def _partner_recent_documents(self, base_domain, limit=6, deadline=None, period=None):
        """The contact's newest orders, invoices, and purchases, merged by date."""
        documents = []
        for model_name, extra_domain in (
            ('sale.order', []),
            ('account.move', [('move_type', 'in', ['out_invoice', 'out_refund', 'in_invoice', 'in_refund'])]),
            ('purchase.order', []),
        ):
            if not self._model_has_access(model_name):
                continue
            self._keep_deadline(deadline)
            date_field = DOCUMENT_DATES[model_name]
            records = self.env[model_name].search(
                base_domain + [('state', '!=', 'cancel')] + extra_domain + self._documents_of(model_name, period),
                order='%s desc, id desc' % date_field, limit=limit)
            states = dict(records._fields['state']._description_selection(self.env))
            for record in records:
                day = record[date_field] or record.create_date
                label, tone = presentation.status(record, record.state, states.get(record.state, record.state))
                documents.append({
                    'model': model_name,
                    'id': record.id,
                    'model_label': presentation.document_type(record, record._description),
                    'move_type': record.move_type if model_name == 'account.move' else '',
                    'reference': record.display_name,
                    'date': presentation.company_date(self.env, day),
                    'date_raw': str(day or '')[:10],
                    'amount': self._format_currency(record.currency_id, record.amount_total),
                    'state_label': label,
                    'status_tone': tone,
                    'action': {
                        'type': 'ir.actions.act_window',
                        'res_model': model_name,
                        'res_id': record.id,
                        'views': [[False, 'form']],
                        'target': 'current',
                    },
                })
        documents.sort(key=lambda doc: doc['date_raw'], reverse=True)
        return documents[:limit]
