"""What the Doctor knows about each problem beyond the check itself.

For every check code: how urgent it is, which cure solves it when the check
does not name one, and how to stop it from coming back. Kept in one place so
the engine, the problem list and the guide use the same rules.
"""

# Urgency, in the order a warehouse should work on problems.
TIERS = [
    ('stop', 'Stops work now'),
    ('risk', 'Orders at risk'),
    ('numbers', 'Stock or value is wrong'),
    ('money', 'Money tied up'),
    ('tidy', 'Tidy up'),
]
TIER_RANK = {code: rank for rank, (code, _label) in enumerate(TIERS, start=1)}

TIER_BY_CODE = {
    # Work cannot go on until this is solved.
    'empty_transfer': 'stop', 'no_quantity': 'stop', 'lot_missing': 'stop', 'serial_quantity': 'stop',
    'serial_duplicate': 'stop', 'lot_wrong_product': 'stop', 'lot_create_not_allowed': 'stop',
    'uom_rounding': 'stop', 'view_location': 'stop', 'company_mismatch': 'stop', 'lot_valuation': 'stop',
    'access': 'stop', 'rehearsal': 'stop', 'reservation_mismatch': 'stop', 'quant_in_view': 'stop',
    'quant_company': 'stop', 'quality_pending': 'stop', 'carrier_no_weight': 'stop',
    # Customers, production or receipts will be short or late.
    'not_enough_stock': 'risk', 'waiting_other': 'risk', 'phantom_reservation': 'risk', 'expired_lot': 'risk',
    'replenish_failed': 'risk', 'no_supply': 'risk', 'shortage': 'risk', 'order_waiting': 'risk',
    'po_no_receipt': 'risk', 'so_no_delivery': 'risk', 'mo_components': 'risk', 'repair_parts': 'risk',
    'short_shipped': 'risk', 'late_delivery': 'risk', 'vendor_late': 'risk', 'min_too_low': 'risk',
    'ready_late': 'risk', 'deadline_issue': 'risk', 'negative_result': 'risk', 'mto_waiting': 'risk',
    # The records say something the shelf or the ledger does not.
    'reservation_on_closed': 'numbers', 'negative_quant': 'numbers', 'tracked_without_lot': 'numbers',
    'serial_multiple': 'numbers', 'quant_vs_moves': 'numbers', 'duplicate_quants': 'numbers',
    'quant_residue': 'numbers', 'package_elsewhere': 'numbers', 'archived_location': 'numbers',
    'lot_untracked': 'numbers', 'consumable_stock': 'numbers', 'count_variance': 'numbers',
    'large_adjustment': 'numbers', 'phantom_stock': 'numbers', 'count_outdated': 'numbers',
    'count_pending': 'numbers', 'cost_zero': 'numbers', 'vs_accounting': 'numbers', 'value_sign': 'numbers',
    'receipt_no_value': 'numbers', 'landed_draft': 'numbers', 'archived_stock': 'numbers',
    'over_received': 'numbers', 'over_demand': 'numbers', 'transit_stuck': 'numbers',
    'package_location': 'numbers',
    # Stock that sits, expires or goes beyond what is needed.
    'dead_stock': 'money', 'slow_moving': 'money', 'excess_stock': 'money', 'expired': 'money',
    'alert': 'money', 'scrap_rate': 'money',
    # Settings and habits that cause problems later.
    'draft': 'tidy', 'partial_pick': 'tidy', 'not_storable': 'tidy', 'automations': 'tidy', 'archived': 'tidy',
    'count_overdue': 'tidy', 'no_lots': 'tidy', 'manual_reservation': 'tidy', 'rule_no_source': 'tidy',
    'valuation_accounts': 'tidy', 'mo_no_bom': 'tidy', 'location_usage': 'tidy',
}

# The cure used when a check does not name one that changes something.
DEFAULT_CURE = {
    'negative_quant': 'request_count', 'tracked_without_lot': 'request_count', 'serial_multiple': 'request_count',
    'quant_vs_moves': 'request_count', 'count_variance': 'request_count', 'large_adjustment': 'request_count',
    'phantom_stock': 'request_count', 'count_overdue': 'request_count', 'archived_location': 'request_count',
    'transit_stuck': 'request_count',
    'duplicate_quants': 'merge_quants', 'quant_residue': 'merge_quants',
    'reservation_on_closed': 'repair_reservation',
    'count_outdated': 'clear_count',
    'shortage': 'order_now', 'order_waiting': 'order_now',
    'so_no_delivery': 'relaunch', 'po_no_receipt': 'relaunch',
    'expired': 'prepare_scrap',
    'no_lots': 'allow_existing_lots', 'manual_reservation': 'reserve_at_confirm',
    'vendor_late': 'set_vendor_lead', 'min_too_low': 'raise_minimum',
    'landed_draft': 'validate_landed_cost',
    'waiting_other': 'assign_previous',
    'archived_stock': 'unarchive',
}

# Checks whose finding is about stock on hand: a count is the honest cure.
COUNT_CURES = ('request_count',)

PREVENTION = {
    'lot_missing': "Scan lot numbers at reception, or tick Create New on the receipt operation type so numbers are "
                   "entered as goods arrive.",
    'serial_duplicate': "Scan serial numbers instead of typing them, and return units through a return so the "
                        "number leaves stock before it comes back.",
    'uom_rounding': "Do not lower the decimal accuracy of Product Unit once quantities exist, and round quantities "
                    "in imports.",
    'company_mismatch': "Give products, lots and locations the right company, or leave products shared between "
                        "companies.",
    'reservation_mismatch': "Reservations break when stock records are changed outside transfers: imports, scripts, "
                            "or apps writing stock directly. If this comes back, look for such an import or app.",
    'phantom_reservation': "Apply counts only after the reserved transfers are done, or unreserve them first, so a "
                           "count never removes stock that is promised.",
    'not_enough_stock': "Keep reordering rules on products you sell from stock, and let the scheduler reserve "
                        "by date and urgency.",
    'waiting_other': "Validate each step of a multi step route when the goods move, so the next step reserves "
                     "at once.",
    'mto_waiting': "Use Make to Order only for products you never keep in stock; products you stock should "
                   "follow a reordering rule instead.",
    'replenish_failed': "Give every product you replenish a route Odoo can use: Buy with a vendor, or Manufacture "
                        "with a bill of materials.",
    'no_supply': "Set a vendor on products with the Buy route and a bill of materials on those with Manufacture.",
    'shortage': "Add a reordering rule so Odoo orders before the stock runs out, with a minimum that covers "
                "use during the lead time.",
    'order_waiting': "Switch the reordering rule to Auto if nobody orders from the Replenishment screen.",
    'so_no_delivery': "Do not cancel deliveries of confirmed orders; cancel the order line instead.",
    'po_no_receipt': "Do not cancel receipts of confirmed purchases; lower the ordered quantity instead.",
    'mo_components': "Keep reordering rules on components, and confirm manufacturing orders early enough for the "
                     "component lead time.",
    'vendor_late': "Keep the vendor lead time equal to what the vendor really needs, so Odoo orders in time.",
    'min_too_low': "Review reordering minimums when sales or lead times change; Odoo 20 can suggest them.",
    'late_delivery': "Plan deliveries with the real preparation time (security lead time) and validate them when "
                     "they leave.",
    'short_shipped': "Reserve stock before picking, and keep reordering rules on fast sellers.",
    'ready_late': "Validate deliveries the day they leave. A ready transfer left open keeps its stock reserved.",
    'deadline_issue': "Give customers dates that match the replenishment lead time.",
    'negative_quant': "Do not validate more than the location holds: count first, or receive before you ship.",
    'quant_vs_moves': "Change stock only through transfers and counts, never by import or script on stock records.",
    'duplicate_quants': "Odoo merges these on its own schedule; if they come back, an import or app writes stock "
                        "records directly.",
    'count_variance': "Find where the difference comes from: receipts entered with the wrong quantity, picking from "
                      "the wrong bin, unit mixups or loss. Counting again only hides it.",
    'large_adjustment': "Count twice before applying large differences, and record why.",
    'phantom_stock': "Count slow locations on a schedule so stock that is not there leaves the books.",
    'count_outdated': "Apply counts soon after they are entered, before more goods move.",
    'count_pending': "Apply or clear counts the same week they are made.",
    'count_overdue': "Plan counts so each location is counted at least once a year.",
    'cost_zero': "Set a cost on products before receiving them, or receive them through a purchase order.",
    'vs_accounting': "Post the stock closing entry each period, and keep valuation accounts on product categories.",
    'value_sign': "Avoid delivering before receiving; negative stock makes the average cost wrong.",
    'receipt_no_value': "Receive through purchase orders with prices, or set a cost before receiving.",
    'landed_draft': "Validate landed costs when the freight bill arrives, before the goods are sold.",
    'dead_stock': "Buy slow products to order, and review the stock before it ages.",
    'slow_moving': "Lower the reordering maximum of products that sell slower than they are bought.",
    'excess_stock': "Keep purchases within the reordering maximum.",
    'expired': "Sell lots by removal date: use the FEFO removal strategy on stock locations.",
    'alert': "Use the FEFO removal strategy so the oldest lots leave first.",
    'scrap_rate': "Find why goods are scrapped: damage at reception, handling or expiry.",
    'draft': "Confirm transfers when they are created, or delete drafts nobody needs.",
    'no_lots': "Tick Use Existing lots on operation types that move tracked products.",
    'manual_reservation': "Reserve at confirmation unless you really assign stock by hand.",
    'valuation_accounts': "Set the valuation account on every product category that is valued automatically.",
    'transit_stuck': "Validate the receiving step of inter warehouse transfers when the goods arrive.",
    'location_usage': "Leave the type of Odoo's partner and virtual locations as Odoo created them.",
}

PREVENTION_DEFAULT = "If it comes back after being solved, look for the habit or setting that causes it."

# A cause that explains other problems of the same product. The lower the index, the deeper the cause:
# a problem is explained by the deepest cause that lists its check.
ROOT_ORDER = ('reservation_mismatch', 'receipt_blocked', 'replenish_failed', 'no_supply', 'order_waiting',
              'shortage')
EXPLAINS = {
    'reservation_mismatch': ('phantom_reservation',),
    'receipt_blocked': ('not_enough_stock', 'mo_components', 'repair_parts', 'waiting_other', 'shortage'),
    'replenish_failed': ('not_enough_stock', 'mo_components', 'repair_parts', 'shortage', 'order_waiting'),
    'no_supply': ('not_enough_stock', 'mo_components', 'repair_parts', 'shortage', 'order_waiting'),
    'order_waiting': ('not_enough_stock', 'mo_components', 'repair_parts', 'shortage'),
    'shortage': ('not_enough_stock', 'mo_components', 'repair_parts'),
}

# Problems listed once for all the products they concern (one line "Slow moving stock: 240 products"), because
# each product on its own adds a line without adding a cause. Problems that take part in a chain of causes
# (replenishment, availability, reservations) stay one per product.
GROUP_PER_CHECK = ('dead_stock', 'slow_moving', 'excess_stock', 'cost_zero', 'value_sign', 'receipt_no_value',
                   'alert', 'expired', 'consumable_stock', 'lot_untracked', 'quant_residue', 'duplicate_quants',
                   'archived_stock', 'tracked_without_lot', 'count_pending', 'count_overdue', 'count_outdated',
                   'large_adjustment', 'count_variance', 'phantom_stock', 'scrap_rate', 'negative_quant',
                   'quant_vs_moves', 'package_elsewhere', 'serial_multiple', 'transit_stuck', 'min_too_low',
                   'over_received', 'short_shipped', 'ready_late', 'deadline_issue', 'draft', 'late_delivery')
