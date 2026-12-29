"""Ready-made comparisons. Each recipe returns a dictionary in the export format of recon.comparison.

Recipes only appear when the models they read are installed. Accounts are looked up in the database when the
recipe is created, so the comparison works at once and can then be changed freely.
"""


def _key(name, **kw):
    vals = {'name': name, 'sequence': kw.pop('sequence', 10), 'ignore_case': True, 'trim': True,
            'remove_spaces': False, 'remove_punctuation': False, 'strip_zeros': False, 'regex': False}
    vals.update(kw)
    return vals


def _measure(name, kind='amount', **kw):
    vals = {'name': name, 'code': kw.pop('code', name.lower().replace(' ', '_')), 'sequence': kw.pop('sequence', 10),
            'kind': kind, 'digits': 0 if kind == 'count' else 2, 'tolerance_abs': kw.pop('tolerance_abs', 0.0),
            'tolerance_pct': 0.0, 'is_primary': kw.pop('is_primary', False), 'alert_threshold': 0.0}
    vals.update(kw)
    return vals


def _source(name, seq, model=None, source_type='model', keys=None, measures=None, **kw):
    vals = {'name': name, 'sequence': seq, 'source_type': source_type, 'model': model, 'domain': kw.pop('domain', '[]'),
            'date_path': kw.pop('date_path', False), 'date_mode': kw.pop('date_mode', 'inherit'),
            'compute_mode': kw.pop('compute_mode', 'auto'), 'posted_only': kw.pop('posted_only', True),
            'keys': keys or [], 'measures': measures or []}
    if model and 'company_path' not in kw:
        kw['company_path'] = 'company_id'
    vals.update(kw)
    return vals


def _sk(key, path, expression=False):
    return {'key': key, 'path': path, 'expression': expression}


def _sm(measure, path=False, aggregator='sum', factor=1.0, expression=False, constant=0.0):
    return {'measure': measure, 'path': path, 'aggregator': aggregator, 'factor': factor,
            'expression': expression, 'constant': constant}


def _explainer(name, reason, model, domain, key_paths=False, amount_path=False, factor=1.0, date_path=False,
               period_filter='none', help_text='', company_path='company_id', auto_explain=True):
    return {'name': name, 'reason': reason, 'model': model, 'domain': domain, 'key_paths': key_paths,
            'amount_path': amount_path, 'factor': factor, 'date_path': date_path, 'period_filter': period_filter,
            'company_path': company_path, 'auto_explain': auto_explain, 'help_text': help_text}


def _ids(records):
    return repr(sorted(records.ids))


# ----------------------------------------------------------------------
# Recipes
# ----------------------------------------------------------------------

def stock_vs_ledger(env, company):
    categories = env['product.category'].with_company(company).search([])
    accounts = categories.mapped('property_stock_valuation_account_id')
    if 'account_stock_valuation_id' in company._fields:
        accounts |= company.account_stock_valuation_id
    move_fields = env['account.move']._fields
    manual = "('move_id.stock_move_ids', '=', False)"
    if 'product_value_id' in move_fields:
        manual += ", ('move_id.product_value_id', '=', False)"
    if 'closing_datetime' in move_fields:
        manual += ", ('move_id.closing_datetime', '=', False)"
    return {
        'name': 'Stock value vs stock accounts',
        'code': 'STK-GL',
        'category': 'Inventory',
        'mode': 'balance', 'period_mode': 'as_of', 'period_preset': 'last_month',
        'description': '<p>The value of the stock on hand (Inventory) should equal the balance of the stock valuation '
                       'accounts (Accounting) at the same date, per valuation account.</p>'
                       '<p>Usual causes of differences: manual journal entries on the stock account, draft entries, '
                       'periodic valuation not yet closed for the period, products whose category points to another '
                       'account, negative stock, and valuation switched on while stock existed.</p>',
        'keys': [_key('Valuation account')],
        'measures': [_measure('Value', is_primary=True, tolerance_abs=1.0)],
        'sources': [
            _source('Stock value (Inventory)', 10, 'product.product',
                    domain="[('is_storable', '=', True)]", compute_mode='records', date_mode='none',
                    context_expr='{"to_date": date_to}', company_path=False,
                    keys=[_sk('Valuation account', 'categ_id.property_stock_valuation_account_id')],
                    measures=[_sm('Value', 'total_value')]),
            _source('Stock accounts (Accounting)', 20, 'account.move.line',
                    domain="[('account_id', 'in', %s)]" % _ids(accounts), date_path='date', date_mode='as_of',
                    keys=[_sk('Valuation account', 'account_id')], measures=[_sm('Value', 'balance')]),
        ],
        'explainers': [
            _explainer('Manual journal entries on the stock accounts', 'Manual journal entry', 'account.move.line',
                       "[('account_id', 'in', %s), ('parent_state', '=', 'posted'), %s]" % (_ids(accounts), manual),
                       key_paths='account_id', amount_path='balance', date_path='date', period_filter='as_of',
                       help_text='Entries typed by hand on a stock account change the ledger but not the stock value. '
                                 'Reverse them, or post the stock change through an inventory adjustment.'),
            _explainer('Draft entries on the stock accounts', 'Draft entry', 'account.move.line',
                       "[('account_id', 'in', %s), ('parent_state', '=', 'draft')]" % _ids(accounts),
                       key_paths='account_id', amount_path='balance', date_path='date', period_filter='as_of',
                       help_text='Draft entries are not in the balance. Post or delete them.'),
            _explainer('Incoming stock not yet in accounting', 'Timing difference', 'stock.move',
                       "[('state', '=', 'done'), ('is_in', '=', True), ('account_move_id', '=', False)]",
                       key_paths='product_id.categ_id.property_stock_valuation_account_id', amount_path='value',
                       date_path='date', period_filter='as_of',
                       help_text='Receipts valued in Inventory but not posted. With periodic valuation they are posted '
                                 'at the inventory closing; with perpetual valuation check the product category accounts.'),
            _explainer('Outgoing stock not yet in accounting', 'Timing difference', 'stock.move',
                       "[('state', '=', 'done'), ('is_out', '=', True), ('account_move_id', '=', False)]",
                       key_paths='product_id.categ_id.property_stock_valuation_account_id', amount_path='value',
                       factor=-1.0, date_path='date', period_filter='as_of',
                       help_text='Deliveries valued in Inventory but not posted. Run the inventory closing (periodic '
                                 'valuation) or check the accounts of the product category.'),
            _explainer('Company uses periodic valuation', 'Timing difference', 'res.company',
                       "[('inventory_valuation', '=', 'periodic')]", company_path='id',
                       help_text='With periodic valuation the stock accounts change only when the inventory is closed '
                                 '(Inventory, Reporting, Valuation, Closing). Compare at a closing date.'),
            _explainer('Negative stock', 'Negative stock', 'stock.quant',
                       "[('location_id.usage', '=', 'internal'), ('quantity', '<', 0)]",
                       help_text='Negative quantities are valued oddly. Correct them with an inventory adjustment.'),
        ],
    }


def receivable_subledger(env, company, payable=False):
    acc_type = 'liability_payable' if payable else 'asset_receivable'
    move_types = "('in_invoice', 'in_refund', 'in_receipt')" if payable else "('out_invoice', 'out_refund', 'out_receipt')"
    who = 'vendor' if payable else 'customer'
    return {
        'name': 'Open %s documents vs %s account' % ('vendor' if payable else 'customer', 'payable' if payable else 'receivable'),
        'code': 'AP-SUB' if payable else 'AR-SUB',
        'category': 'Accounting',
        'mode': 'balance', 'period_mode': 'none', 'period_preset': 'today',
        'description': '<p>What %ss owe according to their open invoices and credit notes should equal the balance of '
                       'the %s account for each partner.</p><p>Usual causes: payments not matched with invoices, journal '
                       'entries on the account without a partner or with the wrong partner, opening balances imported as '
                       'one entry, and write-offs not reconciled.</p>' % (who, 'payable' if payable else 'receivable'),
        'keys': [_key('Partner')],
        'measures': [_measure('Amount due', is_primary=True, tolerance_abs=0.01)],
        'sources': [
            _source('Open %s documents' % who, 10, 'account.move',
                    domain="[('state', '=', 'posted'), ('move_type', 'in', %s), ('amount_residual', '!=', 0)]" % move_types,
                    keys=[_sk('Partner', 'commercial_partner_id')], measures=[_sm('Amount due', 'amount_residual_signed')]),
            _source('%s account balance' % ('Payable' if payable else 'Receivable'), 20, 'account.move.line',
                    domain="[]", account_type_filter=acc_type, date_path='date', date_mode='none',
                    keys=[_sk('Partner', 'partner_id.commercial_partner_id')], measures=[_sm('Amount due', 'balance')]),
        ],
        'explainers': [
            _explainer('Payments and entries not matched with a document', 'Unreconciled payment', 'account.move.line',
                       "[('account_id.account_type', '=', '%s'), ('parent_state', '=', 'posted'), ('reconciled', '=', False), "
                       "('amount_residual', '!=', 0), ('move_id.move_type', '=', 'entry')]" % acc_type,
                       key_paths='partner_id.commercial_partner_id', amount_path='amount_residual',
                       help_text='Match these payments with the invoices they pay (Reconcile), or with a credit note.'),
            _explainer('Journal items without a partner', 'Missing partner', 'account.move.line',
                       "[('account_id.account_type', '=', '%s'), ('parent_state', '=', 'posted'), ('partner_id', '=', False)]" % acc_type,
                       amount_path='balance',
                       help_text='Every receivable or payable line should have a partner. Correct the entries.'),
        ],
    }


def payable_subledger(env, company):
    return receivable_subledger(env, company, payable=True)


def sales_vs_revenue(env, company):
    return {
        'name': 'Confirmed sales vs revenue in the P&L',
        'code': 'SO-PL',
        'category': 'Sales',
        'mode': 'balance', 'period_mode': 'period', 'period_preset': 'this_year', 'date_grouping': 'month',
        'description': '<p>The sales dashboard counts confirmed orders by order date; the profit and loss counts posted '
                       'revenue by accounting date. This comparison shows, month by month, how far apart they are.</p>'
                       '<p>Usual causes: orders confirmed but not invoiced yet, invoices without an order, down payments, '
                       'credit notes, discounts and revenue booked by journal entries.</p>',
        'keys': [],
        'measures': [_measure('Untaxed amount', is_primary=True, tolerance_abs=1.0)],
        'sources': [
            _source('Confirmed sales orders', 10, 'sale.order', domain="[('state', '=', 'sale')]",
                    date_path='date_order', measures=[_sm('Untaxed amount', 'amount_untaxed')]),
            _source('Revenue accounts', 20, 'account.move.line', account_type_filter='income, income_other',
                    date_path='date', measures=[_sm('Untaxed amount', 'balance', factor=-1.0)]),
        ],
        'explainers': [
            _explainer('Orders not fully invoiced', 'Timing difference', 'sale.order',
                       "[('state', '=', 'sale'), ('invoice_status', '=', 'to invoice')]", date_path='date_order',
                       period_filter='period', amount_path='amount_untaxed', company_path='company_id',
                       help_text='Revenue comes when the order is invoiced. Invoice the orders or accept the timing difference.'),
            _explainer('Revenue booked by journal entries', 'Manual journal entry', 'account.move.line',
                       "[('account_id.account_type', 'in', ('income', 'income_other')), ('parent_state', '=', 'posted'), "
                       "('move_id.move_type', '=', 'entry')]", date_path='date', period_filter='period',
                       amount_path='balance', factor=-1.0,
                       help_text='These entries change the P&L without an order. Check they belong there.'),
        ],
    }


def invoices_vs_revenue(env, company):
    return {
        'name': 'Customer invoices vs revenue accounts',
        'code': 'INV-PL',
        'category': 'Accounting',
        'mode': 'balance', 'period_mode': 'period', 'period_preset': 'this_year', 'date_grouping': 'month',
        'description': '<p>Untaxed invoiced sales (invoices less credit notes) against the revenue accounts, by month.</p>',
        'keys': [],
        'measures': [_measure('Untaxed amount', is_primary=True, tolerance_abs=0.01)],
        'sources': [
            _source('Customer invoices and credit notes', 10, 'account.move',
                    domain="[('state', '=', 'posted'), ('move_type', 'in', ('out_invoice', 'out_refund'))]",
                    date_path='date', measures=[_sm('Untaxed amount', 'amount_untaxed_signed')]),
            _source('Revenue accounts', 20, 'account.move.line', account_type_filter='income, income_other',
                    date_path='date', measures=[_sm('Untaxed amount', 'balance', factor=-1.0)]),
        ],
        'explainers': [
            _explainer('Revenue booked by journal entries', 'Manual journal entry', 'account.move.line',
                       "[('account_id.account_type', 'in', ('income', 'income_other')), ('parent_state', '=', 'posted'), "
                       "('move_id.move_type', 'not in', ('out_invoice', 'out_refund'))]", date_path='date',
                       period_filter='period', amount_path='balance', factor=-1.0,
                       help_text='Entries on revenue accounts that are not invoices.'),
            _explainer('Invoice lines on non-revenue accounts', 'Wrong account', 'account.move.line',
                       "[('move_id.move_type', 'in', ('out_invoice', 'out_refund')), ('parent_state', '=', 'posted'), "
                       "('display_type', '=', 'product'), ('account_id.account_type', 'not in', ('income', 'income_other'))]",
                       date_path='date', period_filter='period', amount_path='balance', factor=-1.0,
                       help_text='Product lines booked on another account (for example deferred revenue or a balance sheet account).'),
        ],
    }


def delivered_vs_invoiced(env, company):
    return {
        'name': 'Delivered vs invoiced quantities (sales)',
        'code': 'SO-QTY',
        'category': 'Sales',
        'mode': 'balance', 'period_mode': 'none', 'period_preset': 'all',
        'description': '<p>For each confirmed order line, the quantity delivered against the quantity invoiced. '
                       'Lines that differ are to be invoiced, over-invoiced, or have a wrong invoicing policy.</p>',
        'keys': [_key('Order line')],
        'measures': [_measure('Quantity', 'quantity', is_primary=True, tolerance_abs=0.0001)],
        'sources': [
            _source('Delivered', 10, 'sale.order.line', domain="[('state', '=', 'sale'), ('display_type', '=', False)]",
                    keys=[_sk('Order line', 'id')], measures=[_sm('Quantity', 'qty_delivered')]),
            _source('Invoiced', 20, 'sale.order.line', domain="[('state', '=', 'sale'), ('display_type', '=', False)]",
                    keys=[_sk('Order line', 'id')], measures=[_sm('Quantity', 'qty_invoiced')]),
        ],
    }


def received_vs_billed(env, company):
    return {
        'name': 'Received vs billed (purchases, goods received not invoiced)',
        'code': 'PO-QTY',
        'category': 'Purchases',
        'mode': 'balance', 'period_mode': 'none', 'period_preset': 'all',
        'description': '<p>For each purchase order line, the quantity and value received against the quantity and '
                       'value billed. The total value difference is the goods received not invoiced (GRNI) to accrue, '
                       'or bills received before the goods.</p>',
        'keys': [_key('Order line')],
        'measures': [_measure('Quantity', 'quantity', tolerance_abs=0.0001, sequence=10),
                     _measure('Value', 'amount', is_primary=True, tolerance_abs=0.01, sequence=20)],
        'sources': [
            _source('Received', 10, 'purchase.order.line',
                    domain="[('state', 'in', ('purchase', 'done')), ('display_type', '=', False)]",
                    keys=[_sk('Order line', 'id')],
                    measures=[_sm('Quantity', 'qty_received'),
                              _sm('Value', 'qty_received', expression='value * rec.price_unit')]),
            _source('Billed', 20, 'purchase.order.line',
                    domain="[('state', 'in', ('purchase', 'done')), ('display_type', '=', False)]",
                    keys=[_sk('Order line', 'id')],
                    measures=[_sm('Quantity', 'qty_invoiced'),
                              _sm('Value', 'qty_invoiced', expression='value * rec.price_unit')]),
        ],
    }


def bank_vs_statements(env, company):
    return {
        'name': 'Bank statements vs bank accounts',
        'code': 'BANK-GL',
        'category': 'Bank and cash',
        'mode': 'balance', 'period_mode': 'as_of', 'period_preset': 'last_month',
        'description': '<p>The total of the bank statement lines of each bank or cash journal against the balance of '
                       'its account in the ledger.</p><p>Usual causes: entries booked directly on the bank account, '
                       'statement lines deleted, payments posted to the bank account instead of the outstanding account.</p>',
        'keys': [_key('Journal')],
        'measures': [_measure('Balance', is_primary=True, tolerance_abs=0.01)],
        'sources': [
            _source('Bank statement lines', 10, 'account.bank.statement.line', domain="[('state', '!=', 'cancel')]",
                    date_path='date', keys=[_sk('Journal', 'journal_id')], measures=[_sm('Balance', 'amount')]),
            _source('Bank and cash accounts', 20, 'account.move.line',
                    domain="[('journal_id.type', 'in', ('bank', 'cash'))]",
                    account_type_filter='asset_cash', date_path='date',
                    keys=[_sk('Journal', 'journal_id')], measures=[_sm('Balance', 'balance')]),
        ],
        'explainers': [
            _explainer('Entries on the bank account without a statement line', 'Manual journal entry', 'account.move.line',
                       "[('account_id.account_type', '=', 'asset_cash'), ('parent_state', '=', 'posted'), "
                       "('move_id.statement_line_id', '=', False)]", key_paths='journal_id', amount_path='balance',
                       date_path='date', period_filter='as_of',
                       help_text='Bank accounts should only move through statement lines. Payments should use the '
                                 'outstanding receipts or payments account until they are matched.'),
        ],
    }


def bank_file_matching(env, company):
    return {
        'name': 'Bank statement file vs bank account lines (matching)',
        'code': 'BANK-MATCH',
        'category': 'Bank and cash',
        'mode': 'match', 'period_mode': 'period', 'period_preset': 'last_month',
        'description': '<p>Upload the bank statement as CSV or Excel (columns Date, Description, Amount). Each bank line '
                       'is matched with a journal item on the bank and outstanding accounts: same amount within three '
                       'days, then similar description, then several items paying one bank line.</p>'
                       '<p>Change the column names on the file source if your bank uses others.</p>',
        'keys': [],
        'measures': [_measure('Amount', is_primary=True, tolerance_abs=0.0)],
        'sources': [
            _source('Bank statement file', 10, source_type='file', date_path='Date', reference_path='Description',
                    label_path='Description', measures=[_sm('Amount', 'Amount')], header_row=1, company_path=False),
            _source('Bank and outstanding accounts', 20, 'account.move.line',
                    domain="[('journal_id.type', 'in', ('bank', 'cash'))]", date_path='date',
                    reference_path='name', label_path='move_id',
                    measures=[_sm('Amount', 'balance')]),
        ],
        'rules': [
            {'name': 'Same amount, close dates', 'sequence': 10, 'use_key': False, 'reference_mode': 'none',
             'similarity': 80, 'amount_tolerance': 0.0, 'date_window': 3, 'group_mode': 'one_one', 'max_group': 3},
            {'name': 'Same amount, similar text, within 15 days', 'sequence': 20, 'use_key': False,
             'reference_mode': 'similar', 'similarity': 60, 'amount_tolerance': 0.0, 'date_window': 15,
             'group_mode': 'one_one', 'max_group': 3},
            {'name': 'Several items for one bank line', 'sequence': 30, 'use_key': False, 'reference_mode': 'none',
             'similarity': 80, 'amount_tolerance': 0.0, 'date_window': 7, 'group_mode': 'many_one', 'max_group': 4},
        ],
    }


def provider_vs_payments(env, company):
    return {
        'name': 'Online payment transactions vs payments in accounting',
        'code': 'PSP-PAY',
        'category': 'Payments',
        'mode': 'balance', 'period_mode': 'period', 'period_preset': 'last_month',
        'description': '<p>Confirmed transactions of each payment provider (Stripe, PayPal, Adyen...) against the '
                       'payments created for them. Differences are paid transactions without a payment (webhook or '
                       'journal problem) or payments without a confirmed transaction.</p>',
        'keys': [_key('Provider')],
        'measures': [_measure('Amount', is_primary=True, tolerance_abs=0.01),
                     _measure('Number', 'count', sequence=20)],
        'sources': [
            _source('Confirmed transactions', 10, 'payment.transaction', domain="[('state', '=', 'done')]",
                    date_path='last_state_change', keys=[_sk('Provider', 'provider_id')],
                    measures=[_sm('Amount', 'amount'), _sm('Number', aggregator='count')]),
            _source('Payments from transactions', 20, 'account.payment',
                    domain="[('payment_transaction_id', '!=', False), ('state', '!=', 'canceled')]",
                    date_path='payment_transaction_id.last_state_change',
                    keys=[_sk('Provider', 'payment_transaction_id.provider_id')],
                    measures=[_sm('Amount', 'amount'), _sm('Number', aggregator='count')]),
        ],
        'explainers': [
            _explainer('Confirmed transactions without a payment', 'Missing record', 'payment.transaction',
                       "[('state', '=', 'done'), ('payment_id', '=', False), ('operation', '!=', 'validation')]",
                       key_paths='provider_id', amount_path='amount', date_path='last_state_change', period_filter='period',
                       help_text='The provider confirmed the payment but Odoo did not create it. Check the webhook and the '
                                 'payment journal of the provider, then post the payment.'),
        ],
    }


def provider_file_matching(env, company):
    return {
        'name': 'Payment provider export vs Odoo transactions (matching)',
        'code': 'PSP-FILE',
        'category': 'Payments',
        'mode': 'match', 'period_mode': 'period', 'period_preset': 'last_month',
        'description': '<p>Upload the payments export of the provider (for example Stripe: id, Amount, Created date, '
                       'Description). Each line is matched with an Odoo transaction by reference, then by amount and date.</p>',
        'keys': [],
        'measures': [_measure('Amount', is_primary=True, tolerance_abs=0.01)],
        'sources': [
            _source('Provider export', 10, source_type='file', date_path='Created date (UTC)', reference_path='Description',
                    label_path='id', measures=[_sm('Amount', 'Amount')], company_path=False),
            _source('Odoo transactions', 20, 'payment.transaction', domain="[('state', 'in', ('done', 'authorized'))]",
                    date_path='last_state_change', reference_path='reference', label_path='reference',
                    measures=[_sm('Amount', 'amount')]),
        ],
        'rules': [
            {'name': 'Same reference', 'sequence': 10, 'use_key': False, 'reference_mode': 'contains', 'similarity': 80,
             'amount_tolerance': 0.01, 'date_window': -1, 'group_mode': 'one_one', 'max_group': 2},
            {'name': 'Same amount within two days', 'sequence': 20, 'use_key': False, 'reference_mode': 'none',
             'similarity': 80, 'amount_tolerance': 0.0, 'date_window': 2, 'group_mode': 'one_one', 'max_group': 2},
        ],
    }


def pos_orders_vs_payments(env, company):
    return {
        'name': 'Point of sale orders vs payments',
        'code': 'POS-PAY',
        'category': 'Point of sale',
        'mode': 'balance', 'period_mode': 'period', 'period_preset': 'last_month',
        'description': '<p>For each session, the total of the orders against the total of the payments taken. '
                       'Differences are unpaid orders, duplicate payments or orders lost during synchronisation.</p>',
        'keys': [_key('Session')],
        'measures': [_measure('Amount', is_primary=True, tolerance_abs=0.01)],
        'sources': [
            _source('Orders', 10, 'pos.order', domain="[('state', 'not in', ('draft', 'cancel'))]", date_path='date_order',
                    keys=[_sk('Session', 'session_id')], measures=[_sm('Amount', 'amount_total')]),
            _source('Payments', 20, 'pos.payment', domain="[]", date_path='payment_date',
                    keys=[_sk('Session', 'session_id')], measures=[_sm('Amount', 'amount')]),
        ],
    }


def sale_tax_consistency(env, company):
    return {
        'name': 'Order tax vs tax of the order lines',
        'code': 'SO-TAX',
        'category': 'Sales',
        'mode': 'balance', 'period_mode': 'period', 'period_preset': 'last_month',
        'description': '<p>The tax on each sales order against the sum of the tax of its lines. A difference means '
                       'a rounding setting (per line or global), a tax changed after the order, or a customisation.</p>',
        'keys': [_key('Order')],
        'measures': [_measure('Tax', is_primary=True, tolerance_abs=0.0)],
        'sources': [
            _source('Order tax', 10, 'sale.order', domain="[('state', '!=', 'cancel')]", date_path='date_order',
                    keys=[_sk('Order', 'id')], measures=[_sm('Tax', 'amount_tax')]),
            _source('Sum of line tax', 20, 'sale.order.line', domain="[('state', '!=', 'cancel')]",
                    date_path='order_id.date_order', keys=[_sk('Order', 'order_id')], measures=[_sm('Tax', 'price_tax')],
                    compute_mode='records'),
        ],
    }


def payroll_vs_ledger(env, company):
    rules = env['hr.salary.rule'].search([('code', '=', 'NET')]) if 'hr.salary.rule' in env else env['hr.salary.rule']
    accounts = rules.mapped('account_credit') if rules and 'account_credit' in rules._fields else env['account.account']
    return {
        'name': 'Net salaries vs salaries payable',
        'code': 'PAY-GL',
        'category': 'Payroll',
        'mode': 'balance', 'period_mode': 'period', 'period_preset': 'last_month', 'date_grouping': 'month',
        'description': '<p>Net pay of confirmed payslips against the credit to the net salary account(s) in the posted '
                       'payroll entries, by month. Set the account on the second source if no NET rule has an account.</p>',
        'keys': [],
        'measures': [_measure('Net pay', is_primary=True, tolerance_abs=0.01)],
        'sources': [
            _source('Payslips', 10, 'hr.payslip', domain="[('state', 'in', ('validated', 'paid', 'done'))]", date_path='date_to',
                    measures=[_sm('Net pay', 'net_wage')]),
            _source('Net salary account', 20, 'account.move.line',
                    domain="[('account_id', 'in', %s), ('move_id.payslip_ids', '!=', False)]" % _ids(accounts),
                    date_path='date', measures=[_sm('Net pay', 'credit')]),
        ],
    }


def assets_vs_ledger(env, company):
    return {
        'name': 'Fixed asset register vs asset accounts',
        'code': 'FA-GL',
        'category': 'Fixed assets',
        'mode': 'balance', 'period_mode': 'as_of', 'period_preset': 'last_month',
        'description': '<p>The original value of running and closed assets per asset account against the balance of '
                       'that account. Differences are assets bought without an asset record, disposals not booked, or '
                       'imported assets without their entry.</p>',
        'keys': [_key('Asset account')],
        'measures': [_measure('Gross value', is_primary=True, tolerance_abs=0.01)],
        'sources': [
            _source('Asset register', 10, 'account.asset', domain="[('active', '=', True)]",
                    date_path='acquisition_date', date_mode='as_of',
                    keys=[_sk('Asset account', 'account_asset_id')], measures=[_sm('Gross value', 'original_value')]),
            _source('Asset accounts', 20, 'account.move.line', account_type_filter='asset_fixed, asset_non_current',
                    date_path='date', keys=[_sk('Asset account', 'account_id')], measures=[_sm('Gross value', 'balance')]),
        ],
    }


def intercompany_balances(env, company):
    partners = env['res.company'].search([]).mapped('partner_id')
    return {
        'name': 'Intercompany receivables vs payables',
        'code': 'IC-BAL',
        'category': 'Intercompany',
        'mode': 'balance', 'period_mode': 'as_of', 'period_preset': 'last_month', 'company_mode': 'together',
        'description': '<p>What each company is owed by another company should equal what the other company owes it. '
                       'Check it with all companies selected. Differences are invoices booked by one side only, '
                       'timing, or exchange rates.</p>',
        'keys': [_key('Creditor', sequence=10), _key('Debtor', sequence=20)],
        'measures': [_measure('Balance', is_primary=True, tolerance_abs=0.01)],
        'sources': [
            _source('Receivables from group companies', 10, 'account.move.line',
                    domain="[('partner_id', 'in', %s)]" % _ids(partners), account_type_filter='asset_receivable',
                    date_path='date', keys=[_sk('Creditor', 'company_id.partner_id'), _sk('Debtor', 'partner_id')],
                    measures=[_sm('Balance', 'balance')]),
            _source('Payables to group companies', 20, 'account.move.line',
                    domain="[('partner_id', 'in', %s)]" % _ids(partners), account_type_filter='liability_payable',
                    date_path='date', keys=[_sk('Creditor', 'partner_id'), _sk('Debtor', 'company_id.partner_id')],
                    measures=[_sm('Balance', 'balance', factor=-1.0)]),
        ],
    }


def timesheets_vs_file(env, company):
    return {
        'name': 'Timesheets vs time tracker export (Clockify, Toggl, Harvest)',
        'code': 'TS-FILE',
        'category': 'Projects',
        'mode': 'balance', 'period_mode': 'period', 'period_preset': 'last_month', 'date_grouping': 'week',
        'description': '<p>Hours logged in Odoo per employee and week against the hours in an export of the time '
                       'tracker (columns User, Start Date, Duration (decimal)). Map names that differ in Value mapping.</p>',
        'keys': [_key('Employee', remove_punctuation=True)],
        'measures': [_measure('Hours', 'quantity', is_primary=True, tolerance_abs=0.05)],
        'sources': [
            _source('Odoo timesheets', 10, 'account.analytic.line', domain="[('project_id', '!=', False)]",
                    date_path='date', keys=[_sk('Employee', 'employee_id.name')], measures=[_sm('Hours', 'unit_amount')]),
            _source('Time tracker export', 20, source_type='file', date_path='Start Date', company_path=False,
                    keys=[_sk('Employee', 'User')], measures=[_sm('Hours', 'Duration (decimal)')]),
        ],
    }


def budget_vs_actual(env, company):
    return {
        'name': 'Budget vs actual by budget line',
        'code': 'BUD-ACT',
        'category': 'Budgets',
        'mode': 'balance', 'period_mode': 'none', 'period_preset': 'this_year',
        'description': '<p>Budgeted against achieved amounts for every budget line, with a 10 percent tolerance.</p>',
        'keys': [_key('Budget line')],
        'measures': [_measure('Amount', is_primary=True, tolerance_pct=10.0)],
        'sources': [
            _source('Budget', 10, 'budget.line', keys=[_sk('Budget line', 'id')], measures=[_sm('Amount', 'budget_amount')],
                    compute_mode='records'),
            _source('Actual', 20, 'budget.line', keys=[_sk('Budget line', 'id')], measures=[_sm('Amount', 'achieved_amount')],
                    compute_mode='records'),
        ],
    }


def trial_balance_file(env, company):
    return {
        'name': 'Trial balance file vs Odoo balances (migration, other software)',
        'code': 'TB-FILE',
        'category': 'Migration',
        'mode': 'balance', 'period_mode': 'as_of', 'period_preset': 'last_month',
        'description': '<p>Upload a trial balance from the old system, QuickBooks, Xero or the auditor (columns Account, '
                       'Debit, Credit). Each account is compared with the Odoo balance at the same date. Old account '
                       'codes can be translated in Value mapping.</p>',
        'keys': [_key('Account code', remove_spaces=True)],
        'measures': [_measure('Balance', is_primary=True, tolerance_abs=0.01)],
        'sources': [
            _source('Trial balance file', 10, source_type='file', company_path=False,
                    keys=[_sk('Account code', 'Account')],
                    measures=[_sm('Balance', 'Debit', expression='(debit or 0) - (credit or 0)')]),
            _source('Odoo balances', 20, 'account.move.line', date_path='date', date_mode='as_of',
                    keys=[_sk('Account code', 'account_id.code')], measures=[_sm('Balance', 'balance')],
                    compute_mode='group'),
        ],
    }


def channel_stock_file(env, company):
    return {
        'name': 'Odoo stock vs channel or warehouse stock file',
        'code': 'STK-FILE',
        'category': 'Inventory',
        'mode': 'balance', 'period_mode': 'none', 'period_preset': 'today',
        'description': '<p>On hand quantity per product reference against a stock export of Shopify, Amazon, a 3PL '
                       'or a physical count (columns SKU, Quantity).</p>',
        'keys': [_key('SKU', remove_spaces=True)],
        'measures': [_measure('Quantity', 'quantity', is_primary=True, tolerance_abs=0.0001)],
        'sources': [
            _source('Odoo on hand', 10, 'stock.quant', domain="[('location_id.usage', '=', 'internal')]",
                    keys=[_sk('SKU', 'product_id.default_code')], measures=[_sm('Quantity', 'quantity')]),
            _source('Stock file', 20, source_type='file', company_path=False,
                    keys=[_sk('SKU', 'SKU')], measures=[_sm('Quantity', 'Quantity')]),
        ],
    }


def quants_vs_moves(env, company):
    return {
        'name': 'On hand quantities vs stock moves (integrity)',
        'code': 'QUANT-MOVE',
        'category': 'Inventory',
        'mode': 'balance', 'period_mode': 'none', 'period_preset': 'today',
        'description': '<p>The quantity on hand per product and location should equal everything that came in minus '
                       'everything that went out. Differences point to corrupted quants or moves changed after '
                       'validation.</p>',
        'keys': [_key('Product', sequence=10), _key('Location', sequence=20)],
        'measures': [_measure('Quantity', 'quantity', is_primary=True, tolerance_abs=0.0001)],
        'sources': [
            _source('On hand (quants)', 10, 'stock.quant', domain="[('location_id.usage', '=', 'internal')]",
                    keys=[_sk('Product', 'product_id'), _sk('Location', 'location_id')],
                    measures=[_sm('Quantity', 'quantity')]),
            _source('Moves in', 20, 'stock.move.line',
                    domain="[('state', '=', 'done'), ('location_dest_id.usage', '=', 'internal')]",
                    keys=[_sk('Product', 'product_id'), _sk('Location', 'location_dest_id')],
                    measures=[_sm('Quantity', 'quantity_product_uom')]),
            _source('Moves out', 30, 'stock.move.line',
                    domain="[('state', '=', 'done'), ('location_id.usage', '=', 'internal')]",
                    keys=[_sk('Product', 'product_id'), _sk('Location', 'location_id')],
                    measures=[_sm('Quantity', 'quantity_product_uom', factor=-1.0)], merge_into='Moves in'),
        ],
    }


def suspense_zero(env, company):
    accounts = company.account_journal_suspense_account_id | company.transfer_account_id
    if 'account.payment.method.line' in env:
        accounts |= env['account.payment.method.line'].search([('payment_account_id', '!=', False)]).mapped('payment_account_id')
    return {
        'name': 'Suspense and clearing accounts should be zero',
        'code': 'SUSP-0',
        'category': 'Accounting',
        'mode': 'balance', 'period_mode': 'as_of', 'period_preset': 'last_month',
        'description': '<p>Bank suspense, internal transfer and outstanding receipts and payments accounts should be '
                       'empty once everything is matched. Each account is compared with zero.</p>',
        'keys': [_key('Account')],
        'measures': [_measure('Balance', is_primary=True, tolerance_abs=0.01)],
        'auto_certify': 'clean',
        'sources': [
            _source('Clearing accounts', 10, 'account.move.line', domain="[('account_id', 'in', %s)]" % _ids(accounts),
                    date_path='date', keys=[_sk('Account', 'account_id')], measures=[_sm('Balance', 'balance')]),
            _source('Expected', 20, source_type='constant', measures=[_sm('Balance', constant=0.0)], company_path=False),
        ],
        'explainers': [
            _explainer('Unmatched items on the clearing accounts', 'Not matched yet', 'account.move.line',
                       "[('account_id', 'in', %s), ('parent_state', '=', 'posted'), ('reconciled', '=', False)]" % _ids(accounts),
                       key_paths='account_id', amount_path='amount_residual', date_path='date', period_filter='as_of',
                       help_text='Match these items in the bank reconciliation.'),
        ],
    }


def remote_invoices(env, company):
    return {
        'name': 'Invoices per month vs another Odoo database (migration or staging)',
        'code': 'REMOTE-INV',
        'category': 'Migration',
        'mode': 'balance', 'period_mode': 'period', 'period_preset': 'this_year', 'date_grouping': 'month',
        'description': '<p>Totals of posted invoices and bills per month and type in this database against another Odoo '
                       'database, for example the old version before an upgrade or production against staging. Fill in '
                       'the URL, database, login and API key of the second source.</p>',
        'keys': [_key('Type')],
        'measures': [_measure('Total', is_primary=True, tolerance_abs=0.01), _measure('Number', 'count', sequence=20)],
        'sources': [
            _source('This database', 10, 'account.move',
                    domain="[('state', '=', 'posted'), ('move_type', '!=', 'entry')]", date_path='date',
                    keys=[_sk('Type', 'move_type')],
                    measures=[_sm('Total', 'amount_total_signed'), _sm('Number', aggregator='count')]),
            _source('Other database', 20, source_type='remote', remote_model='account.move',
                    remote_domain="[('state', '=', 'posted'), ('move_type', '!=', 'entry')]", date_path='date',
                    company_path=False, keys=[_sk('Type', 'move_type')],
                    measures=[_sm('Total', 'amount_total_signed'), _sm('Number', aggregator='count')]),
        ],
    }


def balance_sheet_balances(env, company):
    report = env.ref('account_reports.balance_sheet')
    return {
        'name': 'Balance sheet balances (assets = liabilities + equity)',
        'code': 'BS-BAL',
        'category': 'Accounting',
        'mode': 'total', 'period_mode': 'as_of', 'period_preset': 'last_month', 'auto_certify': 'clean',
        'description': '<p>Total assets of the balance sheet report against liabilities plus equity. A difference '
                       'points to an account missing from the report layout, an unbalanced opening entry or a '
                       'current year earnings problem.</p>',
        'keys': [],
        'measures': [_measure('Balance', is_primary=True, tolerance_abs=0.01)],
        'sources': [
            _source('Total assets', 10, source_type='report', report_xmlid='account_reports.balance_sheet',
                    report_line_codes='TA', company_path=False, measures=[_sm('Balance', 'balance')]),
            _source('Liabilities and equity', 20, source_type='report', report_xmlid='account_reports.balance_sheet',
                    report_line_codes='LE', company_path=False, measures=[_sm('Balance', 'balance')]),
        ],
    }


def report_receivables_vs_invoices(env, company):
    return {
        'name': 'Receivables on the balance sheet vs open customer invoices',
        'code': 'BS-REC',
        'category': 'Accounting',
        'mode': 'total', 'period_mode': 'none', 'period_preset': 'today',
        'description': '<p>The receivables line of the balance sheet report against what customers owe on open '
                       'invoices and credit notes. Differences come from payments not matched, entries on the '
                       'receivable account without an invoice, or receivable accounts placed elsewhere in the report.</p>',
        'keys': [],
        'measures': [_measure('Amount', is_primary=True, tolerance_abs=0.01)],
        'sources': [
            _source('Balance sheet receivables', 10, source_type='report', report_xmlid='account_reports.balance_sheet',
                    report_line_codes='REC', company_path=False, measures=[_sm('Amount', 'balance')]),
            _source('Open customer documents', 20, 'account.move',
                    domain="[('state', '=', 'posted'), ('move_type', 'in', ('out_invoice', 'out_refund', 'out_receipt')), "
                           "('amount_residual', '!=', 0)]", measures=[_sm('Amount', 'amount_residual_signed')]),
        ],
    }


RECIPES = [
    ('balance_sheet_balances', 'Balance sheet balances (assets = liabilities + equity)', balance_sheet_balances,
     ['module:account_reports'], 'Checks the balance sheet report balances.'),
    ('report_receivables_vs_invoices', 'Balance sheet receivables vs open invoices', report_receivables_vs_invoices,
     ['module:account_reports'], 'The receivables line of the balance sheet against open invoices.'),
    # code, function, models needed, short help
    ('stock_vs_ledger', 'Stock value vs stock accounts', stock_vs_ledger, ['product.value', 'stock.quant'],
     'Inventory value at a date against the stock valuation accounts, with manual entries found for you.'),
    ('ar_subledger', 'Open customer documents vs receivable account', receivable_subledger, ['account.move'],
     'Partner by partner: open invoices against the receivable balance; finds unmatched payments.'),
    ('ap_subledger', 'Open vendor documents vs payable account', payable_subledger, ['account.move'],
     'Partner by partner: open bills against the payable balance.'),
    ('sales_vs_revenue', 'Confirmed sales vs revenue in the P&L', sales_vs_revenue, ['sale.order'],
     'Why the sales dashboard does not match the profit and loss, month by month.'),
    ('invoices_vs_revenue', 'Customer invoices vs revenue accounts', invoices_vs_revenue, ['account.move'],
     'Invoiced sales against revenue accounts; finds manual entries and wrong accounts.'),
    ('delivered_vs_invoiced', 'Delivered vs invoiced quantities (sales)', delivered_vs_invoiced, ['sale.order.line', 'stock.move'],
     'Order lines delivered but not invoiced, or invoiced but not delivered.'),
    ('received_vs_billed', 'Received vs billed (purchases, GRNI)', received_vs_billed, ['purchase.order.line', 'stock.move'],
     'Goods received not invoiced and bills before goods, by order line.'),
    ('bank_vs_statements', 'Bank statements vs bank accounts', bank_vs_statements, ['account.bank.statement.line'],
     'Statement lines per journal against the bank account balance.'),
    ('bank_file_matching', 'Bank statement file vs bank lines (matching)', bank_file_matching, ['account.move.line'],
     'Upload the bank file and match line by line with rules.'),
    ('provider_vs_payments', 'Online payment transactions vs payments', provider_vs_payments, ['payment.transaction', 'account.payment'],
     'Paid transactions without a payment, per provider.'),
    ('provider_file_matching', 'Payment provider export vs Odoo transactions', provider_file_matching, ['payment.transaction'],
     'Match a Stripe or PayPal export with Odoo transactions.'),
    ('pos_orders_vs_payments', 'Point of sale orders vs payments', pos_orders_vs_payments, ['pos.order', 'pos.payment'],
     'Orders against payments for every session.'),
    ('sale_tax_consistency', 'Order tax vs tax of the order lines', sale_tax_consistency, ['sale.order'],
     'Sales orders whose tax total differs from their lines.'),
    ('payroll_vs_ledger', 'Net salaries vs salaries payable', payroll_vs_ledger, ['hr.payslip', 'hr.salary.rule'],
     'Net pay of payslips against the posted payroll entries.'),
    ('assets_vs_ledger', 'Fixed asset register vs asset accounts', assets_vs_ledger, ['account.asset'],
     'Asset values against the fixed asset accounts.'),
    ('intercompany_balances', 'Intercompany receivables vs payables', intercompany_balances, ['account.move.line'],
     'What group companies owe each other, both sides.'),
    ('timesheets_vs_file', 'Timesheets vs time tracker export', timesheets_vs_file, ['account.analytic.line', 'hr.employee'],
     'Hours per employee and week against Clockify, Toggl or Harvest.'),
    ('budget_vs_actual', 'Budget vs actual', budget_vs_actual, ['budget.line'],
     'Budget lines whose actual is more than 10 percent away.'),
    ('trial_balance_file', 'Trial balance file vs Odoo', trial_balance_file, ['account.move.line'],
     'Opening balances, parallel runs, QuickBooks or Xero against Odoo.'),
    ('channel_stock_file', 'Odoo stock vs channel or warehouse file', channel_stock_file, ['stock.quant'],
     'Shopify, Amazon, 3PL or count sheet against on hand.'),
    ('quants_vs_moves', 'On hand vs stock moves (integrity)', quants_vs_moves, ['stock.quant', 'stock.move.line'],
     'Finds corrupted quantities on hand.'),
    ('suspense_zero', 'Suspense and clearing accounts should be zero', suspense_zero, ['account.move.line'],
     'Bank suspense, transfer and outstanding accounts compared with zero.'),
    ('remote_invoices', 'Invoices vs another Odoo database', remote_invoices, ['account.move'],
     'Migration or staging check against a second database.'),
]


def _installed(env, requirement):
    if requirement.startswith('module:'):
        return bool(env['ir.module.module'].sudo().search_count([('name', '=', requirement[7:]), ('state', '=', 'installed')]))
    return requirement in env


def available_recipes(env):
    for code, name, func, models_needed, summary in RECIPES:
        if all(_installed(env, m) for m in models_needed):
            yield code, name, func, summary
