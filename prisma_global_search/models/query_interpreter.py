import re
from datetime import date, timedelta

from odoo import _, api, models

from . import search_text


class GlobalQueryInterpreter(models.AbstractModel):
    """
    Reads what was typed, without looking at the settings of the database:
    - 'universal': Plain numbers or identifiers searching across all business families.
    - 'typed': Canonical shortcodes (e.g. SO 2435, INV 2435, MO 2435, PO 2435).
    - 'customer': Customer/Partner inquiries (e.g. CUST Acme, CUSTOMER Deco).
    """
    _name = 'global.query.interpreter'
    _description = 'Global Search Query Interpreter'

    CANONICAL_SHORTCODES = {
        'SO': ('sale.order', 'all', 'Sales Order'),
        'SALE': ('sale.order', 'all', 'Sales Order'),
        'QUOTE': ('sale.order', 'all', 'Quotation'),
        'QUOTATION': ('sale.order', 'all', 'Quotation'),

        'INV': ('account.move', 'out_invoice', 'Customer Invoice'),
        'INVOICE': ('account.move', 'out_invoice', 'Customer Invoice'),
        'FAC': ('account.move', 'out_invoice', 'Customer Invoice'),

        'BILL': ('account.move', 'in_invoice', 'Vendor Bill'),
        'VBILL': ('account.move', 'in_invoice', 'Vendor Bill'),

        'WH': ('stock.picking', 'all', 'Delivery / Receipt'),
        'DELIVERY': ('stock.picking', 'all', 'Delivery Order'),
        'RECEIPT': ('stock.picking', 'all', 'Receipt'),
        'SHIP': ('stock.picking', 'all', 'Shipment'),
        'PICK': ('stock.picking', 'all', 'Picking'),
        'OUT': ('stock.picking', 'all', 'Delivery Order'),
        'IN': ('stock.picking', 'all', 'Receipt'),

        'MO': ('mrp.production', 'all', 'Manufacturing Order'),
        'MFG': ('mrp.production', 'all', 'Manufacturing Order'),

        'PO': ('purchase.order', 'all', 'Purchase Order'),
        'PURCHASE': ('purchase.order', 'all', 'Purchase Order'),
        'RFQ': ('purchase.order', 'all', 'Request for Quotation'),

        'C': ('res.partner', 'all', 'Contact / Customer'),
        'CONTACT': ('res.partner', 'all', 'Contact / Customer'),
        'CUST': ('res.partner', 'all', 'Customer'),
        'CUSTOMER': ('res.partner', 'all', 'Customer'),
        'PARTNER': ('res.partner', 'all', 'Partner / Contact'),
        'VEND': ('res.partner', 'all', 'Vendor'),
        'VENDOR': ('res.partner', 'all', 'Vendor'),

        'P': ('product.product', 'all', 'Product'),
        'PROD': ('product.product', 'all', 'Product'),
        'PRODUCT': ('product.product', 'all', 'Product'),
        'ITEM': ('product.product', 'all', 'Product'),
    }

    TYPED_PATTERNS = [
        # Whitespace separated (e.g. "SO 2435", "INV 2026/001", "PO 884")
        (r'^(QUOTATION|QUOTE|SALE|SO)\s+([A-Za-z0-9/\-_]+)$', 'SO'),
        (r'^(QUOTATION|QUOTE|SALE|SO)\s*[:\-#/]\s*([A-Za-z0-9/\-_]+)$', 'SO'),
        (r'^(QUOTATION|QUOTE|SALE|SO)(\d+[A-Za-z0-9/\-_]*)$', 'SO'),

        (r'^(INVOICE|INV|FAC)\s+([A-Za-z0-9/\-_]+)$', 'INV'),
        (r'^(INVOICE|INV|FAC)\s*[:\-#/]\s*([A-Za-z0-9/\-_]+)$', 'INV'),
        (r'^(INVOICE|INV|FAC)(\d+[A-Za-z0-9/\-_]*)$', 'INV'),

        (r'^(VBILL|BILL)\s+([A-Za-z0-9/\-_]+)$', 'BILL'),
        (r'^(VBILL|BILL)\s*[:\-#/]\s*([A-Za-z0-9/\-_]+)$', 'BILL'),
        (r'^(VBILL|BILL)(\d+[A-Za-z0-9/\-_]*)$', 'BILL'),

        (r'^(PURCHASE|RFQ|PO)\s+([A-Za-z0-9/\-_]+)$', 'PO'),
        (r'^(PURCHASE|RFQ|PO)\s*[:\-#/]\s*([A-Za-z0-9/\-_]+)$', 'PO'),
        (r'^(PURCHASE|RFQ|PO)(\d+[A-Za-z0-9/\-_]*)$', 'PO'),

        (r'^(MFG|MO)\s+([A-Za-z0-9/\-_]+)$', 'MO'),
        (r'^(MFG|MO)\s*[:\-#/]\s*([A-Za-z0-9/\-_]+)$', 'MO'),
        (r'^(MFG|MO)(\d+[A-Za-z0-9/\-_]*)$', 'MO'),

        (r'^(DELIVERY|RECEIPT|SHIP|PICK|OUT|IN|WH)\s+([A-Za-z0-9/\-_]+)$', 'WH'),
        (r'^(DELIVERY|RECEIPT|SHIP|PICK|OUT|IN|WH)\s*[:\-#/]\s*([A-Za-z0-9/\-_]+)$', 'WH'),
        (r'^(DELIVERY|RECEIPT|SHIP|PICK|OUT|IN|WH)(\d+[A-Za-z0-9/\-_]*)$', 'WH'),

        # Product triggers (Name, internal code, barcode)
        (r'^(PRODUCT|PROD|ITEM)\s*[:\-#/]\s*(.+)$', 'PROD'),
        (r'^(PRODUCT|PROD|ITEM)\s+(.+)$', 'PROD'),
        (r'^(P)\s*[:/]\s*(.+)$', 'PROD'),
        (r'^(P)\s+(.+)$', 'PROD'),

        # Contact / Customer triggers (can have multi-word names)
        (r'^(CONTACT|CUSTOMER|PARTNER)\s*[:\-#/]\s*(.+)$', 'CUSTOMER'),
        (r'^(CONTACT|CUSTOMER|PARTNER)\s+(.+)$', 'CUSTOMER'),
        (r'^(CUST|C)\s*[:/]\s*(.+)$', 'CUSTOMER'),
        (r'^(CUST|C)\s+(.+)$', 'CUSTOMER'),
        (r'^(VENDOR|VEND)\s*[:\-#/]\s*(.+)$', 'VENDOR'),
        (r'^(VENDOR|VEND)\s+(.+)$', 'VENDOR'),
    ]

    @classmethod
    def expand_number(cls, term):
        """Generate sequence zero-padding variants for numeric terms."""
        if not term or not isinstance(term, str):
            return []
        term = term.strip()
        if term.isdigit():
            clean_int = str(int(term))
            variants = [clean_int]
            for width in (2, 3, 4, 5, 6):
                padded = clean_int.zfill(width)
                if padded not in variants:
                    variants.append(padded)
            if term not in variants:
                variants.insert(0, term)
            return variants
        return [term]

    @classmethod
    def normalize_reference(cls, term):
        """
        Normalize document references so inputs like SO2435, SO 2435, SO-2435, SO/2435, 2435
        all generate canonical and padded variants for robust multi-format matching.
        """
        if not term or not isinstance(term, str):
            return []
        term = term.strip()
        variants = [term]

        match = re.match(r'^([A-Za-z]+)[\s\-#/_:]*(\d.*)$', term)
        if match:
            pfx = match.group(1).upper()
            num_part = match.group(2).strip()
            variants.append(f"{pfx} {num_part}")
            variants.append(f"{pfx}{num_part}")
            variants.append(f"{pfx}-{num_part}")
            variants.append(f"{pfx}/{num_part}")
            variants.append(num_part)
            for exp in cls.expand_number(num_part):
                variants.append(exp)
                variants.append(f"{pfx} {exp}")
                variants.append(f"{pfx}{exp}")
                variants.append(f"{pfx}/{exp}")
        elif term.isdigit():
            for exp in cls.expand_number(term):
                variants.append(exp)

        seen = set()
        dedup = []
        for v in variants:
            if v and v not in seen:
                seen.add(v)
                dedup.append(v)
        return dedup

    # Operational phrases, most specific first. Each entry is
    # (key, title, model, label, icon, severity, pattern, domain builder).
    _UNPAID = ('payment_state', 'in', ('not_paid', 'partial'))
    INTENTS = [
        ('overdue_bills', 'Overdue Vendor Bills', 'account.move', 'Vendor Bill',
         'fa-exclamation-triangle', 'danger',
         r'\b(?:overdue|past\s*due|late)\s+(?:vendor\s+)?(?:bills?|payables?)\b',
         lambda today: [('move_type', '=', 'in_invoice'), ('state', '=', 'posted'),
                        GlobalQueryInterpreter._UNPAID, ('invoice_date_due', '<', str(today))]),
        ('overdue_invoices', 'Overdue Invoices', 'account.move', 'Customer Invoice',
         'fa-exclamation-triangle', 'danger',
         r'\b(?:overdue|past\s*due|late)\s+(?:customer\s+)?(?:invoices?|receivables?)\b',
         lambda today: [('move_type', '=', 'out_invoice'), ('state', '=', 'posted'),
                        GlobalQueryInterpreter._UNPAID, ('invoice_date_due', '<', str(today))]),
        ('unpaid_invoices', 'Unpaid Customer Invoices', 'account.move', 'Customer Invoice',
         'fa-clock-o', 'warning',
         r'\b(?:unpaid|open|outstanding)\s+(?:customer\s+)?(?:invoices?|receivables?)\b',
         lambda today: [('move_type', '=', 'out_invoice'), ('state', '=', 'posted'),
                        GlobalQueryInterpreter._UNPAID]),
        ('unpaid_bills', 'Unpaid Vendor Bills', 'account.move', 'Vendor Bill',
         'fa-file-text-o', 'warning',
         r'\b(?:unpaid|open|outstanding)\s+(?:vendor\s+)?(?:bills?|payables?)\b',
         lambda today: [('move_type', '=', 'in_invoice'), ('state', '=', 'posted'),
                        GlobalQueryInterpreter._UNPAID]),
        ('paid_invoices', 'Paid Customer Invoices', 'account.move', 'Customer Invoice',
         'fa-check-circle', 'success', r'\bpaid\s+(?:customer\s+)?invoices?\b',
         lambda today: [('move_type', '=', 'out_invoice'), ('state', '=', 'posted'),
                        ('payment_state', 'in', ('paid', 'in_payment'))]),
        ('late_deliveries', 'Late Deliveries', 'stock.picking', 'Delivery Order',
         'fa-truck', 'danger',
         r'\b(?:late|delayed|overdue)\s+(?:deliveries|delivery|shipments?|transfers?|pickings?)\b',
         lambda today: [('picking_type_code', '=', 'outgoing'), ('state', 'not in', ('done', 'cancel')),
                        '|', ('date_deadline', '<', str(today)), ('scheduled_date', '<', str(today))]),
        ('expiring_quotations', 'Expiring Quotations', 'sale.order', 'Quotation',
         'fa-hourglass-half', 'warning', r'\b(?:expiring|expired)\s+(?:quotations?|quotes?)\b',
         lambda today: [('state', 'in', ('draft', 'sent')),
                        ('validity_date', '<=', str(today + timedelta(days=3)))]),
        ('pending_purchases', 'Purchase Orders Awaiting Approval', 'purchase.order', 'Purchase Order',
         'fa-check-square-o', 'warning',
         r'\b(?:purchase\s*orders?|orders|purchases|pos?|rfqs?)\s+(?:to\s*approve|awaiting\s*approval|pending)\b',
         lambda today: [('state', '=', 'to approve')]),
        ('draft_orders', 'Draft Quotations & Orders', 'sale.order', 'Sales Order',
         'fa-pencil-square-o', 'info',
         r'\b(?:draft|open)\s+(?:sales\s+)?(?:orders?|quotations?|quotes?)\b',
         lambda today: [('state', 'in', ('draft', 'sent'))]),
    ]

    # Plain document names. With other words they scope the search to that
    # document type: "invoices for Azure", "azure orders", "deliveries today".
    ENTITIES = [
        (r'purchase\s+orders?|purchases?|rfqs?', 'purchase.order', 'Purchase Orders', []),
        (r'(?:vendor\s+)?bills?', 'account.move', 'Vendor Bills',
         [('move_type', 'in', ('in_invoice', 'in_refund'))]),
        (r'(?:customer\s+)?invoices?', 'account.move', 'Customer Invoices',
         [('move_type', 'in', ('out_invoice', 'out_refund'))]),
        (r'quotations?|quotes?', 'sale.order', 'Quotations', [('state', 'in', ('draft', 'sent'))]),
        (r'(?:sales?\s+)?orders?|sales', 'sale.order', 'Sales Orders', []),
        (r'deliver(?:y|ies)|shipments?', 'stock.picking', 'Deliveries',
         [('picking_type_code', '=', 'outgoing')]),
        (r'receipts?', 'stock.picking', 'Receipts', [('picking_type_code', '=', 'incoming')]),
    ]

    FILLER_WORDS = {
        'a', 'all', 'an', 'and', 'any', 'are', 'by', 'find', 'for', 'from', 'get', 'give', 'in', 'is',
        'list', 'me', 'of', 'on', 'open', 'our', 'please', 'show', 'the', 'to', 'what', 'which', 'with',
    }

    @classmethod
    def residual_text(cls, query, matched):
        """What the user typed besides the recognised phrase, minus filler words.
        "my" becomes an owner filter."""
        rest = query.replace(matched, ' ', 1) if matched else query

        def without_fillers(text):
            return [
                'owner:me' if word.lower() in ('my', 'mine') else word
                for word in text.split() if word.lower() not in cls.FILLER_WORDS
            ]

        # "from 1 dec", "in june": in a date these words carry meaning.
        dates = search_text.find_date_phrase(rest)
        if not dates:
            return ' '.join(without_fillers(rest))
        start, end = dates
        return ' '.join(without_fillers(rest[:start]) + [rest[start:end]] + without_fillers(rest[end:]))

    @classmethod
    def detect_intent(cls, query, today=None):
        """Recognise an operational phrase or a document name in a query.

        Returns the target model, its base domain and ``residual``: the words that
        still have to match. Returns None for an ordinary search."""
        if not query or not isinstance(query, str):
            return None
        clean = ' '.join(query.split())
        today = today or date.today()

        for key, title, model, label, icon, severity, pattern, build_domain in cls.INTENTS:
            match = re.search(pattern, clean, re.IGNORECASE)
            if match:
                return {
                    'intent': key,
                    'title': title,
                    'target_model': model,
                    'model_label': label,
                    'icon': icon,
                    'severity': severity,
                    'domain': build_domain(today),
                    'residual': cls.residual_text(clean, match.group(0)),
                }

        for pattern, model, label, domain in cls.ENTITIES:
            # Linked with a preposition, or a plural at either end of the query.
            # A singular ("order 26", "invoice azure") is a shortcut instead.
            linked = re.match(r'^(?:my\s+|all\s+)?(%s)\s+(?:for|of|from|to|by)\s+(.+)$' % pattern, clean, re.IGNORECASE)
            match = linked or re.match(r'^(?:my\s+)?(%s)\s+(.+)$' % pattern, clean, re.IGNORECASE)
            entity = match.group(1) if match else None
            if not match:
                match = re.match(r'^(.+)\s+(%s)$' % pattern, clean, re.IGNORECASE)
                entity = match.group(2) if match else None
            if not match or not (linked or entity.lower().endswith('s')):
                continue
            residual = cls.residual_text(clean, entity)
            if not residual:
                continue
            # "vendor bills june" names a document type; "vendor june" is the
            # contact shortcut.
            linked = linked or (' ' in entity and match.start(1) == 0)
            return {
                'intent': 'entity_for_partner',
                'linked': bool(linked),
                'title': label,
                'target_model': model,
                'model_label': label,
                'icon': 'fa-filter',
                'severity': 'info',
                'domain': list(domain),
                'residual': residual,
            }
        return None

    @classmethod
    def _parse(cls, query):
        """The kind of a query and its parts, before the settings of the database
        are looked at. ``term`` is what has to be found."""
        raw = query if isinstance(query, str) else ''
        clean = ' '.join(raw.split())
        if clean.startswith('/') and len(clean) > 1:
            clean = clean[1:].strip()
        parsed = {
            'raw': raw,
            'clean_query': clean,
            'mode': 'universal',
            'is_shorthand': False,
            'is_create_shortcut': False,
            'is_intent': False,
            'intent_data': None,
            'canonical_shortcode': None,
            'prefix': None,
            'target_model': None,
            'model_label': None,
            'term': clean,
            'padded_variants': [],
        }
        if not clean:
            return parsed

        # "overdue invoices", "invoices for azure"
        intent = cls.detect_intent(clean)
        if intent:
            return dict(
                parsed, mode='intent', is_intent=True, intent_data=intent,
                target_model=intent['target_model'], model_label=intent['model_label'])

        # "status draft"
        match = re.match(r'^(?:status|state)\s+([A-Za-z0-9_\-]+)$', clean, re.IGNORECASE)
        if match:
            return dict(parsed, mode='status', prefix='STATUS', term=match.group(1).lower())

        # "WH/OUT/00024" is a reference, although it starts like a shortcut.
        if re.match(r'^WH/[A-Z0-9/\-_]+$', clean, re.IGNORECASE):
            return dict(
                parsed, mode='typed', is_shorthand=True, canonical_shortcode='WH', prefix='WH',
                target_model='stock.picking', padded_variants=[clean])

        # "so 2435", "inv/2026/001", "customer deco"
        for pattern, code in cls.TYPED_PATTERNS:
            match = re.match(pattern, clean, re.IGNORECASE)
            if match:
                target_model, _kind, label = cls.CANONICAL_SHORTCODES[code]
                term = match.group(2).strip()
                return dict(
                    parsed, mode='customer' if target_model == 'res.partner' else 'typed', is_shorthand=True,
                    canonical_shortcode=code, prefix=match.group(1).upper(), target_model=target_model,
                    model_label=label, term=term, padded_variants=cls.normalize_reference(term))

        is_reference = clean.isdigit() or re.match(r'^[A-Za-z]+[\s\-#/_:]*\d', clean)
        return dict(parsed, padded_variants=cls.normalize_reference(clean) if is_reference else [clean])

    @api.model
    def _titles(self):
        """The names of recognised questions in the language of the user."""
        return {
            'Overdue Vendor Bills': _('Overdue Vendor Bills'),
            'Overdue Invoices': _('Overdue Invoices'),
            'Unpaid Customer Invoices': _('Unpaid Customer Invoices'),
            'Unpaid Vendor Bills': _('Unpaid Vendor Bills'),
            'Paid Customer Invoices': _('Paid Customer Invoices'),
            'Late Deliveries': _('Late Deliveries'),
            'Expiring Quotations': _('Expiring Quotations'),
            'Purchase Orders Awaiting Approval': _('Purchase Orders Awaiting Approval'),
            'Draft Quotations & Orders': _('Draft Quotations & Orders'),
            'Purchase Orders': _('Purchase Orders'),
            'Purchase Order': _('Purchase Order'),
            'Vendor Bills': _('Vendor Bills'),
            'Vendor Bill': _('Vendor Bill'),
            'Customer Invoices': _('Customer Invoices'),
            'Customer Invoice': _('Customer Invoice'),
            'Quotations': _('Quotations'),
            'Quotation': _('Quotation'),
            'Sales Orders': _('Sales Orders'),
            'Sales Order': _('Sales Order'),
            'Deliveries': _('Deliveries'),
            'Delivery Order': _('Delivery Order'),
            'Receipts': _('Receipts'),
        }
