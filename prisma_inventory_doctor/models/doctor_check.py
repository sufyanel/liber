from odoo import api, fields, models

from .doctor_catalog import PREVENTION, PREVENTION_DEFAULT, TIER_BY_CODE, TIERS

OLD_DESCRIPTIONS = {'The lot on the line was made for a different product.', 'A done or cancelled transfer still holds a reservation.', 'A serial number always stands for exactly one unit.', 'Stock is recorded on a location that cannot hold stock.', 'Every line has a zero quantity, so there is nothing to move.', 'One serial number shows more than one unit or more than one location.', 'Validating takes more than the location holds.', 'Only picked lines are validated; the rest follow the backorder rule.', 'The quantity entered is higher than the demand.', 'Stock is recorded for a company other than the location owner.', 'The user lacks a right that validation needs.', 'A location shows less than zero.', 'Products without Track Inventory are never reserved or counted.', 'The package on the line sits in another location.', 'The operation type does not allow creating new lots.', 'Tracked products need a lot or serial number on each line.', 'The same serial number is on two lines, or is already in stock.', 'The quantity has more decimals than the unit of measure allows.', 'An archived product or location is still used on the transfer.', 'Stock of a tracked product has no lot or serial number.', 'Validate confirms a draft first and tries to reserve.', 'A transfer without lines cannot be validated.', 'Stock records and open transfer lines disagree on what is reserved.', 'View locations only group other locations and cannot hold stock.', 'The transfer mixes products, locations or lots of different companies.', 'Part of the demand is not reserved. Shows where the stock is and who holds it.', 'A previous transfer in the chain is not done yet.', 'A safe test of the real validation, rolled back afterwards.', 'Automation rules on transfers run during validation and can stop it.', 'Products valued per lot need a lot on every received line.'}

NEW_DESCRIPTIONS = {'draft': 'Looks at drafts whose scheduled date has passed. A draft is not confirmed, so nothing is reserved and it is not in the forecast; a draft past its date was often forgotten.', 'empty_transfer': 'Looks for transfers with no product lines at all. Odoo refuses to validate them.', 'no_quantity': 'Looks at whether every open line is at zero (nothing reserved, nothing entered). Shown only when no availability finding already explains why.', 'lot_missing': 'For products tracked by lot or serial number, on operation types that ask for lots, looks for lines without a number. Odoo refuses to validate them.', 'serial_quantity': 'Looks for serial numbers with a quantity above one on a line. Odoo refuses them.', 'serial_duplicate': 'Looks for a serial number used on two lines, or received while it is already in stock. Odoo refuses both.', 'lot_wrong_product': 'Compares the product of the lot with the product of the line. Odoo refuses a lot of another product.', 'lot_create_not_allowed': 'Looks for new lot names on operation types where Create New is off. Odoo refuses them.', 'uom_rounding': 'Compares each quantity with the decimal accuracy Product Unit, which Odoo 20 uses for every unit. Odoo refuses quantities with more decimals.', 'view_location': 'Looks for lines that take from or put into a view location. Odoo refuses them.', 'company_mismatch': "Runs Odoo's own company check on the transfer, its moves and lines. Odoo refuses records of different companies.", 'lot_valuation': 'For products valued per lot, looks for received lines without a lot. Odoo refuses to value them.', 'access': 'Checks that the user can change transfers, moves and lines, and create lines, as validation does. Odoo refuses otherwise.', 'not_enough_stock': "For each line not fully reserved: counts on hand, reserved for others and free stock in the source location; lists who holds it in Odoo's reservation order (reservation date, urgent first, date), what is on the way and Odoo's forecast, and free stock in other locations. Concludes with one verdict: free now, held by a later transfer, held by earlier ones, free elsewhere, on the way, late, or short.", 'waiting_other': 'Looks for lines that wait for an earlier step of a route (for example Pick before Ship) and shows the state of that step.', 'package_location': 'Compares where the package is with where the line takes it from.', 'archived': 'Looks for archived products or locations still used on an open transfer.', 'negative_result': 'Compares on hand in the source location with what picked lines take out. Odoo allows it, but the location goes below zero.', 'over_demand': 'Compares the quantity on each line with its demand. Odoo accepts more without asking.', 'partial_pick': 'When some lines are picked and others not, says what happens to the others under the backorder setting.', 'not_storable': 'Lists products without Track Inventory: they are never reserved and always validate.', 'automations': 'Lists the active automation rules whose filters match this transfer, its moves or lines. A failing rule stops validation.', 'rehearsal': 'Runs the real validation in a test that is always undone, and reports the message Odoo would show. Skipped when other apps add their own validation steps, until an administrator allows them.', 'reservation_mismatch': 'Compares what stock records say is reserved with what open transfer lines reserve, per product, location, lot and package. A difference causes the "cannot unreserve" error.', 'reservation_on_closed': 'Looks for done or cancelled transfers that still have open lines holding stock.', 'negative_quant': 'Looks for stock below zero in internal locations, and shows the last moves out of that location.', 'quant_in_view': 'Looks for stock recorded on view locations, which cannot hold stock.', 'tracked_without_lot': 'Looks for stock of tracked products without a lot or serial number.', 'serial_multiple': 'Looks for serial numbers with more than one unit or in more than one place.', 'quant_company': 'Looks for stock recorded for a company other than the owner of its location.'}

SEVERITY = [
    ('blocker', 'Blocks validation'),
    ('warning', 'Needs attention'),
    ('info', 'Good to know'),
]


class PrismaDoctorCheck(models.Model):
    _name = 'prisma.doctor.check'
    _description = 'Inventory Doctor check'
    _order = 'scope, sequence, id'

    name = fields.Char(required=True, translate=True)
    code = fields.Char(required=True, readonly=True, help="Internal key used by the engine.")
    scope = fields.Selection([
        ('transfer', 'Transfers'),
        ('stock', 'Stock records and quantities'),
        ('product', 'Products and replenishment'),
        ('valuation', 'Stock value and accounting'),
        ('lot', 'Lots and expiry'),
        ('location', 'Locations and counts'),
        ('order', 'Orders: purchase, sales, manufacturing, repair'),
        ('setup', 'Warehouse and accounting setup'),
    ], required=True, default='transfer', readonly=True)
    area = fields.Selection([
        ('accuracy', 'Accuracy'),
        ('availability', 'Availability'),
        ('replenishment', 'Replenishment'),
        ('valuation', 'Valuation'),
        ('aging', 'Aging'),
        ('setup', 'Setup'),
    ], compute='_compute_area', store=True, help="The Doctor menu this check belongs to.")
    requires = fields.Char(readonly=True, help="Technical names of the apps this check needs, separated by commas.")
    applicable = fields.Boolean(default=True, readonly=True,
                                help="False when an app this check needs is not installed.")
    severity = fields.Selection(SEVERITY, required=True, default='warning',
                                help="How the finding is shown. You can raise or lower it.")
    active = fields.Boolean(default=True, help="Untick to stop running this check.")
    sequence = fields.Integer(default=10)
    description = fields.Text('How it decides', translate=True, help="What the check looks at and how it decides.")
    tier = fields.Selection(TIERS, string='Urgency', default='tidy', required=True,
                            help="Where its problems sit in the Problems list. Problems that stop work come first.")
    tier_synced = fields.Boolean(readonly=True, help="Technical: the default urgency was applied once.")
    prevention = fields.Text('How to keep it away', translate=True,
                             help="Advice shown on a problem, above all when it comes back after being solved.")
    finding_ids = fields.One2many('prisma.doctor.finding', 'check_id')
    open_count = fields.Integer(compute='_compute_open_count', string='Open findings')
    color = fields.Integer(compute='_compute_open_count')

    AREA_BY_CODE = {
        # Accuracy: do the records match the shelf and the move history?
        'archived_stock': 'accuracy', 'count_variance': 'accuracy', 'large_adjustment': 'accuracy',
        'phantom_stock': 'accuracy', 'scrap_rate': 'accuracy',
        # Availability: can orders be served?
        'so_no_delivery': 'availability', 'mo_components': 'availability', 'repair_parts': 'availability',
        'short_shipped': 'availability', 'late_delivery': 'availability',
        # Replenishment: does stock come in on time and in the right quantity?
        'replenish_failed': 'replenishment', 'no_supply': 'replenishment', 'shortage': 'replenishment',
        'order_waiting': 'replenishment', 'po_no_receipt': 'replenishment', 'mo_no_bom': 'replenishment',
        'over_received': 'replenishment', 'vendor_late': 'replenishment', 'min_too_low': 'replenishment',
        # Valuation
        'cost_zero': 'valuation', 'landed_draft': 'valuation',
        # Aging: stock that sits, expires or exceeds what is needed
        'dead_stock': 'aging', 'slow_moving': 'aging', 'excess_stock': 'aging',
        'ready_late': 'availability', 'deadline_issue': 'availability', 'mto_waiting': 'availability',
        'transit_stuck': 'accuracy', 'location_usage': 'setup',
    }
    AREA_BY_SCOPE = {'transfer': 'availability', 'stock': 'accuracy', 'location': 'accuracy', 'lot': 'aging',
                     'valuation': 'valuation', 'setup': 'setup', 'product': 'replenishment',
                     'order': 'availability'}

    @api.depends('code', 'scope')
    def _compute_area(self):
        for check in self:
            check.area = self.AREA_BY_CODE.get(check.code) or self.AREA_BY_SCOPE.get(check.scope, 'setup')

    @api.model
    def _refresh_applicable(self):
        installed = set(self.env['ir.module.module'].sudo().search(
            [('state', 'in', ('installed', 'to install', 'to upgrade'))]).mapped('name'))
        for check in self.sudo().with_context(active_test=False).search([]):
            needed = [m.strip() for m in (check.requires or '').split(',') if m.strip()]
            value = all(m in installed for m in needed)
            if check.applicable != value:
                check.applicable = value

    _code_unique = models.Constraint('unique(code)', 'Each check code can exist only once.')

    @api.depends('finding_ids.state')
    def _compute_open_count(self):
        groups = self.env['prisma.doctor.finding']._read_group(
            [('state', '=', 'open'), ('check_id', 'in', self.ids)], ['check_id'], ['__count'])
        counts = {check.id: count for check, count in groups}
        colors = {'blocker': 1, 'warning': 2, 'info': 4}
        for check in self:
            check.open_count = counts.get(check.id, 0)
            check.color = colors.get(check.severity, 0) if check.open_count else 0

    @api.model
    def _sync_catalog(self):
        """Give checks their urgency and prevention advice, unless a manager changed them."""
        for check in self.sudo().with_context(active_test=False, lang='en_US').search([]):
            vals = {}
            tier = TIER_BY_CODE.get(check.code)
            if not check.tier_synced:
                vals.update(tier=tier or {'blocker': 'stop', 'warning': 'risk'}.get(check.severity, 'tidy'),
                            tier_synced=True)
            if not check.prevention:
                vals['prevention'] = PREVENTION.get(check.code, PREVENTION_DEFAULT)
            if vals:
                check.write(vals)
        self._refresh_descriptions()
        self._refresh_applicable()
        return True

    @api.model
    def _refresh_descriptions(self):
        """Give checks the fuller explanation of version 1.1, unless someone changed the text."""
        for check in self.with_context(lang='en_US').search([('code', 'in', list(NEW_DESCRIPTIONS))]):
            if not check.description or check.description in OLD_DESCRIPTIONS:
                check.description = NEW_DESCRIPTIONS[check.code]

    def action_open_cures(self):
        return self.env['ir.actions.act_window']._for_xml_id('prisma_inventory_doctor.action_doctor_fix')

    def action_open_channels(self):
        return self.env['ir.actions.act_window']._for_xml_id('prisma_inventory_doctor.action_doctor_channel')

    def action_open_history(self):
        return self.env['ir.actions.act_window']._for_xml_id('prisma_inventory_doctor.action_doctor_fix_log')

    def action_open_all_findings(self):
        return self.env['ir.actions.act_window']._for_xml_id('prisma_inventory_doctor.action_doctor_finding')

    def action_open_general(self):
        action = self.env['ir.actions.act_window']._for_xml_id('stock.action_stock_config_settings')
        action['context'] = {'module': 'stock', 'bin_size': False}
        return action

    def action_open_findings(self):
        self.ensure_one()
        action = self.env['ir.actions.act_window']._for_xml_id('prisma_inventory_doctor.action_doctor_finding')
        action['domain'] = [('check_id', '=', self.id)]
        action['context'] = {'search_default_open': 1}
        action['display_name'] = self.name
        return action


class PrismaDoctorFix(models.Model):
    _name = 'prisma.doctor.fix'
    _description = 'Inventory Doctor cure'
    _order = 'sequence, id'

    name = fields.Char(required=True, translate=True)
    code = fields.Char(required=True, readonly=True)
    description = fields.Text(translate=True)
    active = fields.Boolean(default=True, help="Untick to hide this fix everywhere.")
    sequence = fields.Integer(default=10)
    group_id = fields.Many2one('res.groups', string='Who may use it', required=True,
                               help="Members of this group see and use the fix button.")
    needs_confirmation = fields.Boolean(default=True,
                                        help="Ask the user to confirm before the fix changes anything.")
    changes_data = fields.Boolean(readonly=True,
                                  help="Ticked when the fix writes to transfers or stock. Fixes that only open a screen are not ticked.")

    _code_unique = models.Constraint('unique(code)', 'Each fix code can exist only once.')

    def _user_allowed(self, user=None):
        self.ensure_one()
        user = user or self.env.user
        return self.active and self.group_id in user.all_group_ids


class PrismaDoctorFixLog(models.Model):
    _name = 'prisma.doctor.fix.log'
    _description = 'Inventory Doctor cure history'
    _order = 'id desc'

    fix_id = fields.Many2one('prisma.doctor.fix', 'Cure', required=True, ondelete='restrict', index=True)
    user_id = fields.Many2one('res.users', required=True, default=lambda self: self.env.user, ondelete='restrict')
    picking_id = fields.Many2one('stock.picking', string='Transfer', ondelete='set null', index=True)
    product_id = fields.Many2one('product.product', ondelete='set null')
    check_id = fields.Many2one('prisma.doctor.check', ondelete='set null')
    result = fields.Selection([('done', 'Done'), ('failed', 'Failed')], required=True)
    case_id = fields.Many2one('prisma.doctor.case', 'Problem', ondelete='set null', index=True)
    record_count = fields.Integer('Records', default=1, help="Records the cure was applied to.")
    note = fields.Text()
    company_id = fields.Many2one('res.company', required=True, default=lambda self: self.env.company)
