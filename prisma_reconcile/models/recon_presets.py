"""Plain language data choices for the New Reconciliation assistant.

Each choice says where the numbers come from in words an accountant uses. It holds the Odoo model, a default
filter, the date field, the amounts it can add up and what it can be compared per. Options whose field does not
exist in the database (an app not installed, another edition) are left out automatically.
"""

# What a list can be compared per. The key is shared by every choice so two lists can be lined up.
PER = [
    ('total', 'Nothing, one grand total'),
    ('account', 'Account'),
    ('partner', 'Customer or Vendor'),
    ('product', 'Product'),
    ('journal', 'Journal'),
    ('document', 'Document (invoice, order, entry)'),
    ('employee', 'Employee'),
    ('location', 'Location'),
    ('lot', 'Lot or Serial Number'),
    ('session', 'Point of Sale Session'),
    ('method', 'Payment Method or Provider'),
    ('analytic', 'Analytic Account'),
    ('currency', 'Currency'),
    ('salesperson', 'Salesperson'),
    ('month', 'Month'),
]

# Simple filters the assistant can offer for a choice: key -> (label, comodel)
FILTERS = {
    'account': ('Accounts', 'account.account'),
    'journal': ('Journals', 'account.journal'),
    'partner': ('Customers or Vendors', 'res.partner'),
    'product': ('Products', 'product.product'),
}

POSTED = [('parent_state', '=', 'posted')]


def _c(key, label, area, model, help_text, date=None, domain=None, amounts=(), per=None, filters=None, kind='flow'):
    return {'key': key, 'label': label, 'area': area, 'model': model, 'help': help_text, 'date': date,
            'domain': domain or [], 'amounts': list(amounts), 'per': per or {}, 'filters': filters or {}, 'kind': kind}


CHOICES = [
    _c('gl', 'Account balances (journal items)', 'Accounting', 'account.move.line',
       'Posted journal items, the numbers behind the General Ledger. Pick the accounts below: all accounts together always add up to zero.',
       date='date', domain=POSTED, kind='balance',
       amounts=[('Balance', 'balance'), ('Debit', 'debit'), ('Credit', 'credit'), ('Open amount', 'amount_residual'),
                ('Amount in currency', 'amount_currency'), ('Quantity', 'quantity')],
       per={'account': 'account_id', 'partner': 'partner_id', 'product': 'product_id', 'journal': 'journal_id',
            'document': 'move_id', 'currency': 'currency_id'},
       filters={'account': 'account_id', 'journal': 'journal_id', 'partner': 'partner_id', 'product': 'product_id'}),
    _c('customer_invoices', 'Customer invoices and credit notes', 'Customers', 'account.move',
       'Posted customer invoices and credit notes.', date='invoice_date',
       domain=[('move_type', 'in', ('out_invoice', 'out_refund')), ('state', '=', 'posted')],
       amounts=[('Total', 'amount_total_signed'), ('Untaxed amount', 'amount_untaxed_signed'),
                ('Tax', 'amount_tax_signed'), ('Amount due', 'amount_residual_signed')],
       per={'partner': 'commercial_partner_id', 'document': 'id', 'journal': 'journal_id', 'currency': 'currency_id',
            'salesperson': 'invoice_user_id'},
       filters={'journal': 'journal_id', 'partner': 'commercial_partner_id'}),
    _c('open_customer_invoices', 'Unpaid customer invoices', 'Customers', 'account.move',
       'Posted customer invoices and credit notes that are not fully paid.', date='invoice_date', kind='balance',
       domain=[('move_type', 'in', ('out_invoice', 'out_refund')), ('state', '=', 'posted'),
               ('payment_state', 'not in', ('paid', 'reversed'))],
       amounts=[('Amount due', 'amount_residual_signed'), ('Total', 'amount_total_signed')],
       per={'partner': 'commercial_partner_id', 'document': 'id', 'currency': 'currency_id'},
       filters={'partner': 'commercial_partner_id'}),
    _c('vendor_bills', 'Vendor bills and refunds', 'Vendors', 'account.move',
       'Posted vendor bills and refunds.', date='invoice_date',
       domain=[('move_type', 'in', ('in_invoice', 'in_refund')), ('state', '=', 'posted')],
       amounts=[('Total', 'amount_total_signed'), ('Untaxed amount', 'amount_untaxed_signed'),
                ('Tax', 'amount_tax_signed'), ('Amount due', 'amount_residual_signed')],
       per={'partner': 'commercial_partner_id', 'document': 'id', 'journal': 'journal_id', 'currency': 'currency_id'},
       filters={'journal': 'journal_id', 'partner': 'commercial_partner_id'}),
    _c('open_vendor_bills', 'Unpaid vendor bills', 'Vendors', 'account.move',
       'Posted vendor bills and refunds that are not fully paid.', date='invoice_date', kind='balance',
       domain=[('move_type', 'in', ('in_invoice', 'in_refund')), ('state', '=', 'posted'),
               ('payment_state', 'not in', ('paid', 'reversed'))],
       amounts=[('Amount due', 'amount_residual_signed'), ('Total', 'amount_total_signed')],
       per={'partner': 'commercial_partner_id', 'document': 'id', 'currency': 'currency_id'},
       filters={'partner': 'commercial_partner_id'}),
    _c('customer_payments', 'Customer payments', 'Customers', 'account.payment',
       'Payments received from customers, not draft or cancelled.', date='date',
       domain=[('payment_type', '=', 'inbound'), ('state', 'not in', ('draft', 'canceled', 'rejected'))],
       amounts=[('Amount', 'amount_company_currency_signed')],
       per={'partner': 'partner_id', 'journal': 'journal_id', 'document': 'id'},
       filters={'journal': 'journal_id', 'partner': 'partner_id'}),
    _c('vendor_payments', 'Vendor payments', 'Vendors', 'account.payment',
       'Payments sent to vendors, not draft or cancelled.', date='date',
       domain=[('payment_type', '=', 'outbound'), ('state', 'not in', ('draft', 'canceled', 'rejected'))],
       amounts=[('Amount', 'amount_company_currency_signed')],
       per={'partner': 'partner_id', 'journal': 'journal_id', 'document': 'id'},
       filters={'journal': 'journal_id', 'partner': 'partner_id'}),
    _c('bank_lines', 'Bank statement lines', 'Bank and Cash', 'account.bank.statement.line',
       'Lines of your bank statements in Odoo.', date='date',
       amounts=[('Amount', 'amount')],
       per={'journal': 'journal_id', 'partner': 'partner_id', 'document': 'id'},
       filters={'journal': 'journal_id', 'partner': 'partner_id'}),
    _c('sales_orders', 'Confirmed sales orders', 'Sales', 'sale.order',
       'Sales orders that are confirmed.', date='date_order', domain=[('state', '=', 'sale')],
       amounts=[('Total', 'amount_total'), ('Untaxed amount', 'amount_untaxed')],
       per={'partner': 'partner_id', 'document': 'id', 'salesperson': 'user_id', 'currency': 'currency_id'},
       filters={'partner': 'partner_id'}),
    _c('sales_lines', 'Sales order lines', 'Sales', 'sale.order.line',
       'Lines of confirmed sales orders, with ordered, delivered and invoiced quantities.',
       domain=[('state', '=', 'sale')],
       amounts=[('Ordered quantity', 'product_uom_qty'), ('Delivered quantity', 'qty_delivered'),
                ('Invoiced quantity', 'qty_invoiced'), ('Untaxed amount', 'price_subtotal')],
       per={'product': 'product_id', 'partner': 'order_partner_id', 'document': 'order_id'},
       filters={'product': 'product_id', 'partner': 'order_partner_id'}),
    _c('purchase_orders', 'Confirmed purchase orders', 'Purchases', 'purchase.order',
       'Purchase orders that are confirmed.', date='date_approve', domain=[('state', '=', 'purchase')],
       amounts=[('Total', 'amount_total'), ('Untaxed amount', 'amount_untaxed')],
       per={'partner': 'partner_id', 'document': 'id', 'salesperson': 'user_id', 'currency': 'currency_id'},
       filters={'partner': 'partner_id'}),
    _c('purchase_lines', 'Purchase order lines', 'Purchases', 'purchase.order.line',
       'Lines of confirmed purchase orders, with ordered, received and billed quantities.',
       domain=[('order_id.state', '=', 'purchase')],
       amounts=[('Ordered quantity', 'product_qty'), ('Received quantity', 'qty_received'),
                ('Billed quantity', 'qty_invoiced'), ('Untaxed amount', 'price_subtotal')],
       per={'product': 'product_id', 'partner': 'partner_id', 'document': 'order_id'},
       filters={'product': 'product_id', 'partner': 'partner_id'}),
    _c('stock_on_hand', 'Stock on hand', 'Inventory', 'stock.quant',
       'Quantities and value in your internal locations right now.', kind='balance',
       domain=[('location_id.usage', '=', 'internal')],
       amounts=[('Quantity', 'quantity'), ('Value', 'value')],
       per={'product': 'product_id', 'location': 'location_id', 'lot': 'lot_id'},
       filters={'product': 'product_id'}),
    _c('stock_moves', 'Done stock moves', 'Inventory', 'stock.move',
       'Receipts, deliveries and other moves that are done.', date='date', domain=[('state', '=', 'done')],
       amounts=[('Quantity', 'quantity'), ('Value', 'value')],
       per={'product': 'product_id', 'location': 'location_dest_id', 'partner': 'partner_id', 'document': 'picking_id'},
       filters={'product': 'product_id', 'partner': 'partner_id'}),
    _c('pos_orders', 'Point of sale orders', 'Point of Sale', 'pos.order',
       'Paid and posted point of sale orders.', date='date_order', domain=[('state', 'in', ('paid', 'done'))],
       amounts=[('Total', 'amount_total'), ('Paid', 'amount_paid'), ('Tax', 'amount_tax')],
       per={'session': 'session_id', 'partner': 'partner_id', 'document': 'id'},
       filters={'partner': 'partner_id'}),
    _c('pos_payments', 'Point of sale payments', 'Point of Sale', 'pos.payment',
       'Payments taken in the point of sale.', date='payment_date',
       amounts=[('Amount', 'amount')],
       per={'session': 'session_id', 'method': 'payment_method_id', 'document': 'pos_order_id'}),
    _c('payslips', 'Payslips', 'Payroll and Expenses', 'hr.payslip',
       'Validated and paid payslips.', date='date_to', domain=[('state', 'in', ('validated', 'paid', 'done'))],
       amounts=[('Net wage', 'net_wage'), ('Gross wage', 'gross_wage'), ('Basic wage', 'basic_wage')],
       per={'employee': 'employee_id', 'document': 'id'}),
    _c('expenses', 'Employee expenses', 'Payroll and Expenses', 'hr.expense',
       'Approved, posted and paid expenses.', date='date',
       domain=[('state', 'in', ('approved', 'posted', 'in_payment', 'paid', 'done'))],
       amounts=[('Total', 'total_amount')],
       per={'employee': 'employee_id', 'product': 'product_id', 'document': 'id'},
       filters={'product': 'product_id'}),
    _c('assets', 'Fixed assets', 'Accounting', 'account.asset',
       'Running assets from the asset register.', kind='balance', domain=[('state', 'in', ('open', 'paused'))],
       amounts=[('Original value', 'original_value'), ('Book value', 'book_value')],
       per={'account': 'account_asset_id', 'document': 'id'},
       filters={'account': 'account_asset_id'}),
    _c('analytic', 'Analytic lines and timesheets', 'Accounting', 'account.analytic.line',
       'Analytic lines, including timesheets.', date='date',
       amounts=[('Amount', 'amount'), ('Hours or quantity', 'unit_amount')],
       per={'analytic': 'account_id', 'employee': 'employee_id', 'partner': 'partner_id', 'product': 'product_id'},
       filters={'partner': 'partner_id', 'product': 'product_id'}),
    _c('budget', 'Budget lines', 'Accounting', 'budget.line',
       'Lines of your budgets, with the budgeted and achieved amounts.', date='date_from',
       amounts=[('Budgeted', 'budget_amount'), ('Achieved', 'achieved_amount')],
       per={'analytic': 'account_id', 'document': 'budget_analytic_id'}),
    _c('transactions', 'Online payment transactions', 'Bank and Cash', 'payment.transaction',
       'Confirmed transactions from your payment providers.', date='last_state_change', domain=[('state', '=', 'done')],
       amounts=[('Amount', 'amount')],
       per={'method': 'provider_id', 'partner': 'partner_id', 'document': 'id'},
       filters={'partner': 'partner_id'}),
]

# Sources that are not Odoo records
SPECIAL = [
    ('file', 'A file I upload (CSV or Excel)', 'Outside Odoo',
     'A bank statement, a trial balance from another system, a stock count or any export.'),
    ('remote', 'Another Odoo database', 'Outside Odoo', 'Records read from another Odoo over the network.'),
    ('report', 'An accounting report line', 'Accounting', 'A line of the Balance Sheet, Profit and Loss or another report (Enterprise).'),
    ('constant', 'A fixed amount', 'Other', 'An expected number, for example zero for a suspense account.'),
    ('custom', 'Any other Odoo data (advanced)', 'Other', 'Pick the model, filter and fields yourself.'),
]


def _field_ok(env, model, path):
    if not path or path == 'id':
        return True
    rec = env[model]
    for part in path.split('.'):
        field = rec._fields.get(part)
        if not field:
            return False
        if field.relational:
            rec = env[field.comodel_name]
    return True


def _searchable(env, model, path):
    field = env[model]._fields.get(path.split('.')[0])
    return bool(field and (field.store or field.search or field.related))


def available_choices(env):
    """Choices whose model exists, with the amounts and per options that exist in this database."""
    out = {}
    for c in CHOICES:
        if c['model'] not in env:
            continue
        if any(not _field_ok(env, c['model'], d[0]) for d in c['domain'] if isinstance(d, tuple)):
            continue
        item = dict(c)
        # a condition on a field Odoo cannot search (not stored) is left out rather than failing
        item['domain'] = [d for d in c['domain'] if not isinstance(d, tuple) or _searchable(env, c['model'], d[0])]
        item['amounts'] = [a for a in c['amounts'] if _field_ok(env, c['model'], a[1])]
        if not item['amounts']:
            continue
        item['per'] = {k: v for k, v in c['per'].items() if _field_ok(env, c['model'], v)}
        if c['date'] and _field_ok(env, c['model'], c['date']):
            item['per']['month'] = c['date']
        elif c['date']:
            item['date'] = None
        item['filters'] = {k: v for k, v in c['filters'].items() if _field_ok(env, c['model'], v)}
        out[c['key']] = item
    if 'account.report' not in env:
        pass
    for key, label, area, help_text in SPECIAL:
        if key == 'report' and 'account.report' not in env:
            continue
        out[key] = {'key': key, 'label': label, 'area': area, 'help': help_text, 'special': True,
                    'per': {}, 'amounts': [], 'filters': {}, 'kind': 'flow'}
    return out
