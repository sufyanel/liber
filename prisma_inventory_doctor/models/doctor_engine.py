import logging
import os
import traceback
from collections import defaultdict

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.modules import get_module_path
from odoo.tools import float_is_zero
from odoo.tools.safe_eval import safe_eval

from .doctor_catalog import DEFAULT_CURE

_logger = logging.getLogger(__name__)

PARAM = 'prisma_inventory_doctor.'


def qty_text(value):
    """2.0 becomes 2, 2.50 becomes 2.5, so messages read naturally."""
    text = ('%.4f' % (value or 0.0)).rstrip('0').rstrip('.')
    return text if text != '-0' else '0'

# Methods that run while a transfer is validated. Any installed app that is not
# part of Odoo and changes one of them may talk to an outside system, so the
# rehearsal waits until a manager allows that app.
WATCHED_METHODS = {
    'stock.picking': ('button_validate', '_action_done', '_pre_action_done_hook', '_sanity_check',
                      '_send_confirmation_email'),
    'stock.move': ('_action_done', '_action_confirm', '_action_assign'),
    'stock.move.line': ('_action_done', 'create', 'write'),
    'stock.quant': ('_update_available_quantity', '_apply_inventory'),
}

# Known Odoo messages, matched on stable fragments, so a rehearsal error can be
# tied back to a check with a plain explanation and a fix.
KNOWN_ERRORS = [
    ('empty transfer', 'empty_transfer'),
    ('add some items to move', 'empty_transfer'),
    ('zero quantity transfer', 'no_quantity'),
    ('supply a lot/serial', 'lot_missing'),
    ('lot/serial number for product', 'lot_missing'),
    ('unique serial number', 'serial_quantity'),
    ('serial number has already been assigned', 'serial_duplicate'),
    ('is incompatible with this product', 'lot_wrong_product'),
    ('is linked to another product', 'lot_wrong_product'),
    ('not allowed to create a lot or serial', 'lot_create_not_allowed'),
    ("doesn't respect the rounding precision", 'uom_rounding'),
    ('location of type "view"', 'view_location'),
    ('not possible to unreserve more products', 'reservation_mismatch'),
    ('lot valuation enabled', 'lot_valuation'),
    ('is required for product', 'lot_valuation'),
    ('incompatible companies', 'company_mismatch'),
    ('belong to the same company', 'company_mismatch'),
]


def _reasons(env):
    """Why each transfer check matters: the Odoo rule, what Validate does, and what to do.

    Kept in one place so every finding carries its reasoning, even the short ones.
    """
    t = env._
    return {
        'draft': (
            t("A draft transfer is not confirmed, so Odoo has not reserved anything for it and it does not count "
              "in the forecast."),
            t("Validate confirms it first, tries to reserve, then moves what is reserved or entered."),
            t("Confirm it (Mark as To Do) if it is real, or cancel it if it was left behind."),
        ),
        'empty_transfer': (
            t("A transfer moves stock only through its product lines; with none, there is nothing to move."),
            t("Odoo stops with \"You can't validate an empty transfer\"."),
            t("Add the products, or cancel the transfer."),
        ),
        'no_quantity': (
            t("Odoo validates the quantities on the lines: what was reserved, or what someone entered. All lines "
              "are at zero."),
            t("Odoo stops and asks to set some quantities first."),
            t("Reserve with Check Availability, or enter the quantities that really moved."),
        ),
        'lot_missing': (
            t("The product is tracked by lots or serial numbers and the operation type asks for them, so every "
              "moved unit must carry its number."),
            t("Odoo stops and asks for a lot or serial number for this product."),
            t("Open the line details and enter or scan the numbers."),
        ),
        'serial_quantity': (
            t("A serial number identifies one single unit."),
            t("Odoo refuses a serial number with a quantity above one."),
            t("Split the line: one line per serial number, each with quantity 1."),
        ),
        'serial_duplicate': (
            t("A serial number can exist only once in stock at a time."),
            t("Odoo refuses to receive or move the same serial number twice."),
            t("Correct the number on the line, or remove the old unit from stock first."),
        ),
        'lot_wrong_product': (
            t("A lot belongs to one product only."),
            t("Odoo refuses a lot that belongs to another product."),
            t("Choose a lot of this product on the line."),
        ),
        'lot_create_not_allowed': (
            t("The operation type only allows existing lots; new lot names cannot be created from it."),
            t("Odoo refuses the new lot name."),
            t("Choose an existing lot, or tick Create New under Lots and Serial Numbers on the operation type."),
        ),
        'uom_rounding': (
            t("Odoo 20 rounds every quantity to the decimal accuracy \"Product Unit\" (Settings, Technical, Decimal "
              "Accuracy). This quantity has more decimals, usually because the accuracy was lowered after it was "
              "entered or it was imported."),
            t("Odoo refuses a quantity that does not respect the rounding precision."),
            t("Round the quantity (the Fix does it), or raise the decimal accuracy of Product Unit."),
        ),
        'view_location': (
            t("View locations only group other locations; they never hold stock."),
            t("Odoo refuses to move stock into or out of a view location."),
            t("Pick one of its sub locations on the line."),
        ),
        'company_mismatch': (
            t("Records of one company cannot use records of another on the same transfer."),
            t("Odoo stops with an incompatible companies message."),
            t("Use a product, location and operation type of the transfer's company, or share the record."),
        ),
        'lot_valuation': (
            t("The product is valued per lot, so its cost is kept by lot and every received unit needs one."),
            t("Odoo asks for a lot before it can value the receipt."),
            t("Enter the lot on each line."),
        ),
        'access': (
            t("Validating writes transfers, moves and move lines; the user's role must allow each of them."),
            t("Odoo stops with an access error."),
            t("Ask an administrator to add the right to the role of the user, not to the single user."),
        ),
        'waiting_other': (
            t("This line takes its stock from an earlier step (for example Pick before Ship). Odoo only makes it "
              "available when that step is done."),
            t("Nothing is reserved here yet, so only quantities entered by hand would move."),
            t("Process the earlier step first. If this one must leave now, cancel the link by entering the "
              "quantity by hand."),
        ),
        'package_location': (
            t("A package is in one location at a time; the line takes it from somewhere else."),
            t("Odoo moves the package from where the line says, which leaves stock out of line with reality."),
            t("Correct the source of the line, or move the package first."),
        ),
        'archived': (
            t("Archived products and locations are hidden but stay on open transfers."),
            t("Odoo can validate, but the records stay hidden in reports and searches."),
            t("Restore the record (the Fix does it), or remove it from the transfer."),
        ),
        'negative_result': (
            t("Odoo allows stock to go below zero when more leaves a location than it knows is there."),
            t("The transfer is validated and the location shows negative stock."),
            t("Count the location, or correct the quantity or the source location."),
        ),
        'over_demand': (
            t("Odoo accepts more than the demand without asking."),
            t("The extra quantity moves too, and the order shows more delivered or received than asked."),
            t("Make sure the extra really moved; otherwise lower the quantity."),
        ),
        'partial_pick': (
            t("When some lines are marked picked, Odoo validates only those."),
            t("Unpicked lines follow the backorder setting of the operation type."),
            t("Mark the remaining lines picked (the Fix does it) if they moved too."),
        ),
        'not_storable': (
            t("Products without Track Inventory are never reserved and their stock is not counted."),
            t("They always validate, whatever the stock."),
            t("Tick Track Inventory on the product if you want stock counts and reservations."),
        ),
        'automations': (
            t("Automation rules run their actions when the transfer is saved or changes state."),
            t("If an action fails or raises an error, validation stops with that error."),
            t("If validation fails, check these rules first; an administrator can open them in Settings, "
              "Technical, Automation Rules."),
        ),
        'phantom_reservation': (
            t("The reservation was made when the stock was there; later it left the location without a transfer "
              "(an inventory adjustment or a count), and Odoo kept the reservation."),
            t("The transfer looks ready, but the shelf holds less. Validating moves the full quantity anyway and the "
              "location goes below zero."),
            t("Use Reservation repair (the Fix): it releases what cannot be covered and reserves again from real "
              "stock. Then count the location if the shelf differs."),
        ),
        'quality_pending': (
            t("Quality control points on this operation create checks that must be passed or failed."),
            t("Validate opens the checks first. Users who are not quality managers cannot validate before doing "
              "them (\"You still need to do the quality checks!\")."),
            t("Press Quality Checks and record each result."),
        ),
        'carrier_no_weight': (
            t("The carrier creates the shipping label at validation, and the parcel weight comes from the product "
              "weights or the packages."),
            t("Odoo stops: \"The package cannot be created because the total weight of the products in the picking "
              "is 0.0\"."),
            t("Set the weight on the products, or put the goods in a package with a weight."),
        ),
        'expired_lot': (
            t("The lot's dates come from the product's expiration settings."),
            t("Validate asks you to confirm that expired goods are moved."),
            t("Take another lot, or confirm only if moving expired goods is intended (for example to scrap them)."),
        ),
        'rehearsal': (
            t("Inventory Doctor ran the real validation in a test that is always undone, to catch what the "
              "checks above cannot see."),
            t("The same message appears when you press Validate."),
            t("Read the message; if it comes from another app, its maker can explain it."),
        ),
    }


class PrismaDoctorEngine(models.AbstractModel):
    _name = 'prisma.doctor.engine'
    _description = 'Inventory Doctor engine'

    # ------------------------------------------------------------------
    # Settings helpers
    # ------------------------------------------------------------------
    @api.model
    def _param(self, key, default=False):
        icp = self.env['ir.config_parameter'].sudo()
        if isinstance(default, bool):
            return icp.get_bool(PARAM + key, default)
        if isinstance(default, int):
            return icp.get_int(PARAM + key, default)
        return icp.get_str(PARAM + key, default)

    @api.model
    def _active_checks(self, scope):
        checks = self.env['prisma.doctor.check'].sudo().search([('scope', '=', scope)])
        installed = self.env['ir.module.module'].sudo()._installed()
        return {check.code: check for check in checks
                if all(m.strip() in installed for m in (check.requires or '').split(',') if m.strip())}

    @api.model
    def _fix(self, code):
        return self.env['prisma.doctor.fix'].sudo().search([('code', '=', code)], limit=1)

    @api.model
    def _pick_cure(self, code, res):
        """The cure for a finding: the one the check names, or the catalog's cure when the check only opens a screen."""
        named = res.get('fix')
        default = DEFAULT_CURE.get(code)
        if default and (not named or named in ('open_record', 'open_stock', 'open_lines', 'open_previous')) \
                and not res.get('keep_fix'):
            named = default
        fix = named and self._fix(named)
        return fix if fix and fix.active else False

    @api.model
    def _ignored_picking_types(self):
        ids = self._param('ignored_type_ids', '')
        return [int(i) for i in ids.split(',') if i.strip().isdigit()]

    # ------------------------------------------------------------------
    # Entry points
    # ------------------------------------------------------------------
    @api.model
    def diagnose_pickings(self, pickings, rehearse=None):
        """Run every active transfer check on ``pickings`` and store the findings.

        Old open findings of these transfers are replaced, so the list always
        matches the transfer as it is now. Solved and ignored findings are kept
        as history, except ignored ones that come back: they stay ignored.
        """
        checks = self._active_checks('transfer')
        Finding = self.env['prisma.doctor.finding'].sudo()
        if rehearse is None:
            rehearse = self._param('rehearsal', True)
        ignored_types = self._ignored_picking_types()
        now = fields.Datetime.now()
        for picking in pickings:
            if picking.state in ('done', 'cancel') or picking.picking_type_id.id in ignored_types:
                Finding.search([('picking_id', '=', picking.id), ('state', '=', 'open')]).write(
                    {'state': 'solved', 'solved_on': now})
                picking.sudo().write({'doctor_status': 'ok', 'doctor_checked_on': now, 'doctor_blocker_count': 0})
                continue
            results = self._run_transfer_checks(picking, checks)
            if rehearse and 'rehearsal' in checks and not any(
                    (r.get('severity') or checks[r['code']].severity) == 'blocker' for r in results):
                results = self._explain(results + self._rehearsal_findings(picking, checks))
            self._store_findings(picking, results, checks)
        return True

    @api.model
    def _store_findings(self, picking, results, checks):
        Finding = self.env['prisma.doctor.finding'].sudo()
        now = fields.Datetime.now()
        previous = Finding.search([('picking_id', '=', picking.id), ('state', 'in', ('open', 'ignored'))])
        ignored_keys = {self._finding_key(f) for f in previous if f.state == 'ignored'}
        open_by_key = {self._finding_key(f): f for f in previous if f.state == 'open'}
        kept = Finding
        vals_list = []
        for res in results:
            check = checks[res['code']]
            vals = {
                'check_id': check.id,
                'severity': res.get('severity') or check.severity,
                'message': res['message'],
                'facts': res.get('facts') or False,
                'cause': res.get('cause') or False,
                'impact': res.get('impact') or False,
                'action_text': res.get('action') or False,
                'verdict': res.get('verdict') or False,
                'ledger_ids': [(5, 0, 0)] + [(0, 0, dict(line, sequence=i)) for i, line in enumerate(res.get('ledger', []))],
                'picking_id': picking.id,
                'move_id': res.get('move_id'),
                'move_line_id': res.get('move_line_id'),
                'product_id': res.get('product_id'),
                'location_id': res.get('location_id'),
                'lot_id': res.get('lot_id'),
                'related_picking_ids': [(6, 0, res.get('related_picking_ids', []))],
                'suggestion_ids': [(0, 0, s) for s in res.get('suggestions', [])],
                'company_id': picking.company_id.id,
            }
            fix = self._pick_cure(res['code'], res)
            vals['fix_id'] = fix.id if fix else False
            vals.update(quantity=res.get('quantity') or 0.0, value=res.get('value') or 0.0,
                        cure_value=res.get('cure_value') or 0.0)
            key = self._finding_key_from_vals(vals)
            if key in ignored_keys:
                continue
            existing = open_by_key.pop(key, None)
            if existing:
                # Same problem as last time: refresh it, keep the date it was first seen.
                existing.suggestion_ids.unlink()
                existing.ledger_ids.unlink()
                existing.write({k: v for k, v in vals.items() if k not in ('check_id', 'picking_id', 'company_id')})
                kept |= existing
            else:
                vals_list.append(vals)
        for gone in open_by_key.values():
            gone.write({'state': 'solved', 'solved_on': now})
        created = Finding.create(vals_list)
        current = kept | created
        blockers = len(current.filtered(lambda f: f.severity == 'blocker'))
        warnings = len(current.filtered(lambda f: f.severity == 'warning'))
        status = 'blocked' if blockers else 'warning' if warnings else 'info' if current else 'ok'
        picking.sudo().write({
            'doctor_summary': self._picking_summary(picking, current),
            'doctor_status': status,
            'doctor_checked_on': now,
            'doctor_blocker_count': blockers,
            'doctor_age_bucket': picking._doctor_age_bucket(),
        })

    def _picking_summary(self, picking, findings):
        """One line that says how the transfer stands, healthy or not."""
        if findings:
            worst = findings.sorted(lambda f: (f.severity_rank, f.id))[0]
            more = len(findings) - 1
            return worst.message + (' ' + _("(and %s more)", more) if more else '')
        moves = self._open_moves(picking)
        if picking.state == 'draft':
            return _("Draft, scheduled %(date)s; nothing is reserved until it is confirmed.",
                     date=self._date_text(picking.scheduled_date))
        if picking.state == 'assigned':
            if all(m._should_bypass_reservation() for m in moves):
                return _("Ready: the goods come from outside the warehouse, so nothing needs reserving. Enter the "
                         "quantities and validate.")
            return _("Ready: every line is reserved (%(count)s) and nothing blocks validation.", count=len(moves))
        if picking.state == 'waiting':
            return _("Waits for an earlier step; Odoo reserves when it is done.")
        return _("No problem found.")

    @staticmethod
    def _finding_key(finding):
        return (finding.check_id.id, finding.move_id.id or False, finding.move_line_id.id or False,
                finding.product_id.id or False)

    @staticmethod
    def _finding_key_from_vals(vals):
        return (vals['check_id'], vals.get('move_id') or False, vals.get('move_line_id') or False,
                vals.get('product_id') or False)

    # ------------------------------------------------------------------
    # Transfer checks
    # ------------------------------------------------------------------
    @api.model
    def _run_transfer_checks(self, picking, checks):
        results = []
        for code in checks:
            method = getattr(self, '_check_%s' % code, None)
            if not method:
                continue
            try:
                found = method(picking) or []
            except Exception:  # a broken check must never stop the others
                _logger.exception("Inventory Doctor check %s failed on %s", code, picking.display_name)
                continue
            for res in found:
                res['code'] = res.pop('code_override', None) or code
            results += [r for r in found if r['code'] in checks]
        return self._explain(results)

    @api.model
    def _explain(self, results):
        """Add the reasoning to every finding and drop findings another one already explains."""
        codes = {r['code'] for r in results}
        if codes & {'not_enough_stock', 'waiting_other'}:
            # The availability findings say why the lines are at zero, with the numbers.
            results = [r for r in results if r['code'] != 'no_quantity']
        reasons = _reasons(self.env)
        for res in results:
            cause, impact, action = reasons.get(res['code'], (False, False, False))
            res.setdefault('cause', cause)
            res.setdefault('impact', impact)
            res.setdefault('action', action)
        return results

    def _prec(self):
        return self.env['decimal.precision'].precision_get('Product Unit')

    def _open_moves(self, picking):
        return picking.move_ids.filtered(lambda m: m.state not in ('done', 'cancel'))

    def _check_draft(self, picking):
        """A draft is normal while it is prepared; it is worth a note once its date has passed."""
        if picking.state == 'draft' and picking.scheduled_date and picking.scheduled_date < fields.Datetime.now():
            return [{'message': _("Still a draft, although it was scheduled for %(date)s.",
                                  date=self._date_text(picking.scheduled_date)),
                     'facts': _("Created %(created)s, scheduled %(date)s, never confirmed.",
                                created=self._date_text(picking.create_date),
                                date=self._date_text(picking.scheduled_date))}]
        return []

    def _check_empty_transfer(self, picking):
        if not picking.move_ids and not picking.move_line_ids:
            return [{'message': _("There are no products on this transfer. Add at least one product "
                                  "before you validate, or cancel the transfer if it is not needed.")}]
        return []

    def _check_no_quantity(self, picking):
        moves = self._open_moves(picking)
        if not moves:
            return []
        has_pick = any(m.picked for m in moves)
        considered = moves.filtered(lambda m: not has_pick or m.picked)
        if picking.state != 'draft' and all(float_is_zero(m.quantity, precision_digits=self._prec()) for m in considered):
            Quant = self.env['stock.quant'].sudo()
            reservable = moves.filtered(lambda m: m.product_id.is_storable and not m._should_bypass_reservation())
            has_free = any(m.product_id.uom_id.compare(Quant._get_available_quantity(m.product_id, m.location_id), 0) > 0
                           for m in reservable)
            if reservable and not has_free:
                message = _("Every line is at zero because nothing could be reserved. The \"Not reserved\" "
                            "finding below shows why.")
                fix = 'open_lines'
            elif reservable:
                message = _("No quantity is set on any line. Nothing was reserved and nobody entered "
                            "a quantity, so Odoo has nothing to move. Check availability first, or "
                            "enter the quantities you actually moved.")
                fix = 'check_availability'
            else:
                message = _("No quantity is set on any line. Enter the quantities you actually moved, "
                            "then validate.")
                fix = 'open_lines'
            return [{'message': message, 'fix': fix, 'move_id': considered[:1].id}]
        return []

    def _lines_to_check_for_lots(self, picking):
        ptype = picking.picking_type_id
        if not (ptype.use_create_lots or ptype.use_existing_lots):
            return self.env['stock.move.line']
        lines = picking.move_line_ids.filtered(
            lambda ml: ml.state not in ('done', 'cancel') and ml.product_id.tracking in ('lot', 'serial'))
        with_qty = lines.filtered(lambda ml: ml.picked and ml.uom_id.compare(ml.quantity, 0) > 0)
        return with_qty or lines

    def _check_lot_missing(self, picking):
        res = []
        ptype = picking.picking_type_id
        can_generate = ptype.use_create_lots and picking.picking_type_code in ('incoming', 'mrp_operation')
        generate_text = _("Enter or scan the numbers written on the goods. If the goods carry none, the cure gives "
                          "them numbers from the product's sequence, as the Generate button of the detailed "
                          "operations does.")
        setting = _("%(type)s: Use Existing ones %(existing)s, Create New %(new)s.", type=ptype.display_name,
                    existing=_('on') if ptype.use_existing_lots else _('off'),
                    new=_('on') if ptype.use_create_lots else _('off'))
        for ml in self._lines_to_check_for_lots(picking).filtered(lambda l: not l.lot_id and not l.lot_name):
            kind = _('serial number') if ml.product_id.tracking == 'serial' else _('lot number')
            res.append({
                'facts': _("%(product)s is tracked by %(kind)s. Quantity on the line: %(qty)s. %(setting)s",
                           product=ml.product_id.display_name, kind=kind, qty=qty_text(ml.quantity),
                           setting=setting),
                'message': _("%(product)s: %(kind)s missing on a line.",
                             product=ml.product_id.display_name, kind=kind),
                'move_line_id': ml.id, 'move_id': ml.move_id.id, 'product_id': ml.product_id.id,
                'fix': 'generate_lots' if can_generate and ml.location_id.usage not in ('internal', 'transit')
                else 'open_lines',
                **({'action': generate_text} if can_generate and ml.location_id.usage not in ('internal', 'transit')
                   else {}),
            })
        # Tracked moves without any detailed line yet
        ptype = picking.picking_type_id
        if ptype.use_create_lots or ptype.use_existing_lots:
            for move in self._open_moves(picking).filtered(
                    lambda m: m.product_id.tracking in ('lot', 'serial') and not m.move_line_ids
                    and m.uom_id.compare(m.product_uom_qty, 0) > 0 and (m.picked or picking.state == 'draft')):
                res.append({
                    'message': _("%(product)s is tracked but has no detailed lines, so no lot or serial "
                                 "number is entered yet.", product=move.product_id.display_name),
                    'facts': _("Demand %(qty)s, tracked by %(kind)s, no line holds a number. %(type)s: Create New "
                               "%(create)s, Use Existing %(use)s.", qty=qty_text(move.product_uom_qty),
                               kind=_('serial number') if move.product_id.tracking == 'serial' else _('lot number'),
                               type=ptype.display_name, create=_('on') if ptype.use_create_lots else _('off'),
                               use=_('on') if ptype.use_existing_lots else _('off')),
                    'move_id': move.id, 'product_id': move.product_id.id,
                    'fix': 'generate_lots' if can_generate and move.location_id.usage not in ('internal', 'transit')
                    else 'open_lines',
                    **({'action': generate_text} if can_generate and move.location_id.usage not in
                       ('internal', 'transit') else {}),
                })
        return res

    def _check_serial_quantity(self, picking):
        res = []
        for ml in picking.move_line_ids.filtered(
                lambda l: l.state not in ('done', 'cancel') and l.product_id.tracking == 'serial'
                and (l.lot_id or l.lot_name)):
            if ml.product_id.uom_id.compare(ml.quantity_product_uom, 1.0) > 0:
                res.append({
                    'message': _("Serial number %(serial)s of %(product)s has a quantity of %(qty)s. "
                                 "A serial number always stands for exactly one unit; split the line "
                                 "into one line per serial number.",
                                 serial=ml.lot_id.name or ml.lot_name, product=ml.product_id.display_name,
                                 qty=qty_text(ml.quantity_product_uom)),
                    'move_line_id': ml.id, 'move_id': ml.move_id.id, 'product_id': ml.product_id.id,
                    'fix': 'open_lines',
                })
        return res

    def _check_serial_duplicate(self, picking):
        res = []
        lines = picking.move_line_ids.filtered(
            lambda l: l.state not in ('done', 'cancel') and l.product_id.tracking == 'serial'
            and (l.lot_id or l.lot_name) and l.uom_id.compare(l.quantity, 0) > 0)
        seen = defaultdict(lambda: self.env['stock.move.line'])
        for ml in lines:
            seen[(ml.product_id.id, ml.lot_id.name or ml.lot_name)] |= ml
        for (product_id, serial), group in seen.items():
            if len(group) > 1:
                res.append({
                    'message': _("Serial number %(serial)s of %(product)s is used on %(count)s lines of this "
                                 "transfer. Each serial number may appear only once.",
                                 serial=serial, product=group[0].product_id.display_name, count=len(group)),
                    'move_line_id': group[0].id, 'product_id': product_id, 'fix': 'open_lines',
                })
        # Receiving a serial number that is already in stock somewhere
        incoming = lines.filtered(lambda l: l.location_id.usage in ('supplier', 'production', 'inventory'))
        if incoming:
            Quant = self.env['stock.quant'].sudo()
            for ml in incoming:
                lot = ml.lot_id or self.env['stock.lot'].sudo().search(
                    [('product_id', '=', ml.product_id.id), ('name', '=', ml.lot_name),
                     ('company_id', 'in', [ml.company_id.id, False])], limit=1)
                if not lot:
                    continue
                quants = Quant.search([('lot_id', '=', lot.id), ('location_id.usage', 'in', ('internal', 'transit')),
                                       ('quantity', '>', 0)])
                if quants:
                    res.append({
                        'message': _("Serial number %(serial)s of %(product)s is already in stock at %(where)s. "
                                     "Odoo will refuse to receive the same serial number twice. Check the number, "
                                     "or remove the old unit from stock first.",
                                     serial=lot.name, product=ml.product_id.display_name,
                                     where=', '.join(quants.location_id.mapped('display_name'))),
                        'move_line_id': ml.id, 'product_id': ml.product_id.id, 'lot_id': lot.id,
                        'fix': 'open_lines',
                    })
        return res

    def _check_lot_wrong_product(self, picking):
        res = []
        for ml in picking.move_line_ids.filtered(
                lambda l: l.state not in ('done', 'cancel') and l.lot_id
                and l.lot_id.sudo().product_id != l.product_id):
            res.append({
                'message': _("Lot %(lot)s belongs to %(other)s, not to %(product)s. Pick the right lot on the line.",
                             lot=ml.lot_id.name, other=ml.lot_id.sudo().product_id.display_name,
                             product=ml.product_id.display_name),
                'move_line_id': ml.id, 'product_id': ml.product_id.id, 'lot_id': ml.lot_id.id, 'fix': 'open_lines',
            })
        return res

    def _check_lot_create_not_allowed(self, picking):
        if picking.picking_type_id.use_create_lots:
            return []
        res = []
        for ml in picking.move_line_ids.filtered(
                lambda l: l.state not in ('done', 'cancel') and l.lot_name and not l.lot_id):
            res.append({
                'message': _("The line of %(product)s carries a new lot name %(lot)s, but the operation type "
                             "%(type)s does not allow creating lots. Choose an existing lot, or tick "
                             "\"Create New\" under Lots and Serial Numbers on the operation type.",
                             product=ml.product_id.display_name, lot=ml.lot_name,
                             type=picking.picking_type_id.display_name),
                'move_line_id': ml.id, 'product_id': ml.product_id.id, 'fix': 'open_lines',
            })
        return res

    def _check_uom_rounding(self, picking):
        res = []
        prec = self._prec()
        for ml in picking.move_line_ids.filtered(lambda l: l.state not in ('done', 'cancel')):
            rounded = ml.uom_id.round(ml.quantity, rounding_method='HALF-UP')
            if not float_is_zero(rounded - ml.quantity, precision_digits=prec):
                res.append({
                    'message': _("%(product)s: %(qty)s %(uom)s has more decimals than Odoo allows; rounded it "
                                 "would be %(rounded)s.",
                                 product=ml.product_id.display_name, qty=qty_text(ml.quantity), uom=ml.uom_id.name,
                                 rounded=rounded),
                    'facts': _("Decimal accuracy of Product Unit: %(digits)s decimals. Quantity on the line: %(qty)s.",
                               digits=prec, qty=qty_text(ml.quantity)),
                    'move_line_id': ml.id, 'product_id': ml.product_id.id, 'fix': 'round_quantities',
                })
        return res

    def _check_over_demand(self, picking):
        res = []
        for move in self._open_moves(picking).filtered(lambda m: m.product_uom_qty):
            if move.uom_id.compare(move.quantity, move.product_uom_qty) > 0:
                res.append({
                    'message': _("%(product)s: %(qty)s %(uom)s entered while %(demand)s were asked for. "
                                 "Odoo accepts the extra quantity, so make sure it really moved.",
                                 product=move.product_id.display_name, qty=qty_text(move.quantity),
                                 demand=qty_text(move.product_uom_qty), uom=move.uom_id.name),
                    'move_id': move.id, 'product_id': move.product_id.id, 'fix': 'open_lines',
                })
        return res

    def _check_view_location(self, picking):
        res = []
        for ml in picking.move_line_ids.filtered(lambda l: l.state not in ('done', 'cancel')):
            for loc in (ml.location_id, ml.location_dest_id):
                if loc.usage == 'view':
                    res.append({
                        'message': _("A line of %(product)s uses %(location)s, which is a view location. "
                                     "View locations only group other locations and cannot hold stock. "
                                     "Choose one of its sub locations on the line.",
                                     product=ml.product_id.display_name, location=loc.display_name),
                        'move_line_id': ml.id, 'product_id': ml.product_id.id, 'location_id': loc.id,
                        'fix': 'open_lines',
                    })
        return res

    def _check_waiting_other(self, picking):
        res = []
        states = dict(self.env['stock.picking']._fields['state']._description_selection(self.env))
        for move in self._open_moves(picking):
            previous = move.move_orig_ids.filtered(lambda m: m.state not in ('done', 'cancel'))
            if not previous:
                continue
            pickings = previous.picking_id
            others = previous.filtered(lambda m: not m.picking_id)
            names = pickings.mapped('name') + [m.reference or m.display_name for m in others]
            facts = [_("%(name)s is %(state)s, scheduled %(date)s.", name=p.name, state=states.get(p.state, p.state),
                       date=self._date_text(p.scheduled_date)) for p in pickings[:6]]
            for other in others[:4]:
                facts.append(_("%(name)s is not done yet.", name=other.reference or other.display_name))
            blocked = pickings.filtered(lambda p: p.doctor_status == 'blocked')
            if blocked:
                facts.append(_("%(names)s cannot be validated itself: open it to see why.",
                               names=', '.join(blocked.mapped('name'))))
            # Make to Order: the line waits for its own purchase or production while stock sits on the shelf.
            upstream_external = previous.filtered(
                lambda m: m.location_id.usage in ('supplier', 'production') or not m.picking_id)
            free = 0.0
            if upstream_external and move.procure_method == 'make_to_order':
                try:
                    free = max(move.with_context(prisma_doctor_probe=True)._get_available_quantity(
                        move.location_id), 0.0)
                except Exception:  # noqa: BLE001 the probe is a convenience only
                    free = 0.0
            if move.product_id.uom_id.compare(free, 0) > 0:
                uom = move.product_id.uom_id
                res.append({
                    'code_override': 'mto_waiting',
                    'facts': '\n'.join(facts + [_("Free in %(source)s right now: %(free)s %(uom)s.",
                                                  source=move.location_id.display_name, free=qty_text(free),
                                                  uom=uom.name)]),
                    'message': _("%(product)s waits for %(steps)s although %(free)s %(uom)s is free on the shelf.",
                                 product=move.product_id.display_name, steps=', '.join(names), free=qty_text(free),
                                 uom=uom.name),
                    'cause': _("The line uses Make to Order: Odoo linked it to its own purchase or manufacturing "
                               "order when it was confirmed, so it waits for that order and never takes the stock "
                               "already in %(source)s.", source=move.location_id.display_name),
                    'impact': _("The customer waits for goods you already have, and the stock on the shelf stays "
                                "unused."),
                    'action': _("Use the stock on hand (the cure unlinks the line from its order and reserves "
                                "the free stock; the order stays open and refills the stock), or remove Make to "
                                "Order from the product if you keep it in stock."),
                    'move_id': move.id, 'product_id': move.product_id.id,
                    'related_picking_ids': pickings.ids, 'fix': 'use_stock', 'quantity': move.product_qty,
                })
                continue
            ready = pickings and all(p.state == 'assigned' for p in pickings) and not others
            res.append({
                'facts': '\n'.join(facts),
                'message': _("%(product)s waits for the earlier step %(steps)s.",
                             product=move.product_id.display_name, steps=', '.join(names)),
                'move_id': move.id, 'product_id': move.product_id.id,
                'related_picking_ids': pickings.ids,
                'fix': 'open_previous' if ready or blocked else 'assign_previous', 'keep_fix': bool(ready or blocked),
            })
        return res

    # ------------------------------------------------------------------
    # Availability: why a line is not reserved, from Odoo's own numbers
    # ------------------------------------------------------------------
    @staticmethod
    def _queue_key(move):
        """Odoo's scheduler reserves moves in this order: reservation date, urgent first, date, id."""
        return (move.reservation_date or fields.Date.to_date('1970-01-01'), 0 if move.priority == '1' else 1,
                move.date or fields.Datetime.now(), move.id)

    def _date_text(self, value):
        if not value:
            return ''
        return fields.Date.to_string(fields.Date.context_today(self, value)) if isinstance(value, type(
            fields.Datetime.now())) else fields.Date.to_string(value)

    def _incoming_moves(self, product, source):
        """Open moves bringing the product into the warehouse of the source (receipts, production, transit)."""
        scope = source.warehouse_id.view_location_id or source
        inside = self.env['stock.location'].sudo().search([('id', 'child_of', scope.id)]).ids
        return self.env['stock.move'].sudo().search([
            ('product_id', '=', product.id),
            ('state', 'in', ('waiting', 'confirmed', 'partially_available', 'assigned')),
            ('location_dest_id', 'in', inside),
            ('location_id', 'not in', inside),
        ], order='date, id', limit=20)

    def _availability(self, move):
        """Every number needed to explain the reservation of one move."""
        product, source = move.product_id, move.location_id
        uom = product.uom_id
        Quant = self.env['stock.quant'].sudo()
        quants = Quant.search([('product_id', '=', product.id), ('location_id', 'child_of', source.id),
                               ('location_id.usage', 'in', ('internal', 'transit'))])
        on_hand = sum(quants.mapped('quantity'))
        # The move applies Odoo's own context (for example product_expiry skips lots past their removal date).
        free = max(move._get_available_quantity(source), 0.0)
        expired = 0.0
        if 'removal_date' in Quant._fields and product.tracking != 'none' and getattr(product, 'use_expiration_date', False):
            limit = move.date or fields.Datetime.now()
            expired = sum(quants.filtered(lambda q: q.removal_date and q.removal_date < limit).mapped('quantity'))
        reserved_here = sum(move.move_line_ids.mapped('quantity_product_uom'))
        missing = move.product_qty - reserved_here
        lines = self.env['stock.move.line'].sudo().search([
            ('product_id', '=', product.id), ('location_id', 'child_of', source.id),
            ('state', 'not in', ('done', 'cancel')), ('quantity_product_uom', '>', 0),
            ('move_id', '!=', move.id), ('move_id', '!=', False)])
        mine = self._queue_key(move)
        holders = []
        for other in lines.move_id:
            qty = sum(lines.filtered(lambda l, other=other: l.move_id == other).mapped('quantity_product_uom'))
            holders.append({'move': other, 'qty': qty, 'ahead': self._queue_key(other) < mine})
        holders.sort(key=lambda h: self._queue_key(h['move']))
        incoming = [{'move': m, 'qty': m.product_qty} for m in self._incoming_moves(product, source)]
        try:
            forecast_qty, forecast_date = move.forecast_availability, move.forecast_expected_date
        except Exception:  # the forecast is a convenience; never let it stop the check
            forecast_qty, forecast_date = 0.0, False
        return {
            'uom': uom, 'on_hand': on_hand, 'free': free, 'expired': expired, 'reserved_here': reserved_here, 'missing': missing,
            'holders': holders, 'ahead': sum(h['qty'] for h in holders if h['ahead']),
            'behind': sum(h['qty'] for h in holders if not h['ahead']), 'incoming': incoming,
            'forecast_qty': forecast_qty, 'forecast_date': forecast_date,
        }

    def _check_not_enough_stock(self, picking):
        res = []
        if picking.state == 'draft':
            return res
        nothing_reserved = all(float_is_zero(m.quantity, precision_digits=self._prec())
                               for m in self._open_moves(picking))
        for move in self._open_moves(picking):
            if move._should_bypass_reservation() or move.move_orig_ids.filtered(
                    lambda m: m.state not in ('done', 'cancel')):
                continue
            data = self._availability(move)
            uom = data['uom']
            if uom.compare(data['missing'], 0) <= 0:
                continue
            res.append(self._availability_finding(picking, move, data, nothing_reserved))
        return res

    def _availability_finding(self, picking, move, data, nothing_reserved):
        product, source, uom = move.product_id, move.location_id, data['uom']
        ptype = move.picking_type_id or picking.picking_type_id
        company = move.company_id or picking.company_id
        doc_word = _("this transfer") if picking else _("this order")
        q = lambda value: '%s %s' % (qty_text(value), uom.name)  # noqa: E731
        missing, free = data['missing'], data['free']
        still = max(missing - free, 0.0)
        suggestions = self._stock_suggestions(product, source, company)
        elsewhere = sum(s['free_qty'] for s in suggestions if s['kind'] in ('warehouse', 'company'))
        ahead = [h for h in data['holders'] if h['ahead']]
        behind = [h for h in data['holders'] if not h['ahead']]

        # What we see
        facts = [_("Needed here: %(need)s. Reserved for it: %(reserved)s. Still to reserve: %(missing)s.",
                   need=q(move.product_qty), reserved=q(data['reserved_here']), missing=q(missing)),
                 _("In %(source)s: %(on_hand)s on hand, %(held)s reserved for other transfers, %(free)s free.",
                   source=source.display_name, on_hand=q(data['on_hand']),
                   held=q(data['ahead'] + data['behind']), free=q(free))]
        if uom.compare(data.get('expired', 0.0), 0) > 0:
            facts.append(_("Of the stock on hand, %(qty)s is past its removal date: Odoo no longer reserves it.",
                           qty=q(data['expired'])))
        if ahead:
            facts.append(_("Ahead of this one in Odoo's order: %(list)s.", list=', '.join(
                '%s (%s)' % (h['move'].reference or h['move'].picking_id.name, q(h['qty'])) for h in ahead[:6])))
        if behind:
            facts.append(_("Behind this one in Odoo's order: %(list)s.", list=', '.join(
                '%s (%s)' % (h['move'].reference or h['move'].picking_id.name, q(h['qty'])) for h in behind[:6])))
        if data['incoming']:
            facts.append(_("On the way: %(list)s.", list=', '.join(
                '%s %s on %s' % (i['move'].reference or i['move'].picking_id.name or '', q(i['qty']),
                                 self._date_text(i['move'].date)) for i in data['incoming'][:6])))
        else:
            facts.append(_("Nothing is on the way to this warehouse."))
        if uom.compare(elsewhere, 0) > 0:
            facts.append(_("Free in other locations: %(list)s.", list=', '.join(
                '%s (%s)' % (s['location_name'], q(s['free_qty'])) for s in suggestions
                if s['kind'] in ('warehouse', 'company'))[:400]))
        if data['forecast_date']:
            facts.append(_("Odoo's forecast for this line: available on %(date)s.",
                           date=self._date_text(data['forecast_date'])))

        # Verdict, cause and what to do
        method = ptype.reservation_method
        fix = False
        if uom.compare(free, 0) > 0:
            verdict = 'free_now'
            if method == 'manual':
                cause = _("Reservation is manual on %(type)s: Odoo reserves only when someone presses Check "
                          "Availability.", type=ptype.display_name)
            elif method == 'by_date' and move.reservation_date and move.reservation_date > fields.Date.context_today(self):
                cause = _("%(type)s reserves a set number of days before the scheduled date, so this line is "
                          "reserved on %(date)s.", type=ptype.display_name,
                          date=self._date_text(move.reservation_date))
            else:
                cause = _("The stock became free after this one was confirmed (a receipt, a count, or "
                          "another transfer released it). Odoo does not go back to reserve it until the next "
                          "scheduler run or until someone presses Check Availability.")
            message = _("%(product)s: %(free)s free in %(source)s, not reserved here yet.",
                        product=product.display_name, free=q(min(free, missing)), source=source.display_name)
            action = _("Press Check Availability to reserve it now.")
            fix = 'check_availability'
        elif behind and uom.compare(data['behind'], still) >= 0:
            verdict = 'held_by_later'
            message = _("%(product)s: the stock is reserved by transfers that come after this one.",
                        product=product.display_name)
            cause = _("Odoo reserves on a first come basis: whoever was checked first keeps the stock, even if "
                      "it is scheduled later or less urgent. It never moves a reservation from one transfer to "
                      "another on its own.")
            action = _("Take the reservation from the later transfer (the Fix does this and puts that transfer "
                       "back to waiting), or mark this one urgent and reserve again.")
            fix = 'take_reservation'
        elif uom.compare(elsewhere, 0) > 0 and uom.compare(elsewhere, still) >= 0:
            verdict = 'elsewhere'
            message = _("%(product)s: none free in %(source)s, but enough is free in another location.",
                        product=product.display_name, source=source.display_name)
            cause = _("Odoo reserves only inside the source location (%(source)s) and its sub "
                      "locations. Stock in other locations is not used.", source=source.display_name)
            action = _("Move the stock into %(source)s with an internal transfer, or take it from the location "
                       "listed below (Take from here).", source=source.display_name)
            fix = 'take_from_location'
        elif data['incoming'] and data['forecast_date']:
            first = data['incoming'][0]['move']
            doc = first.reference or first.picking_id.name or ''
            overdue = data['forecast_date'] < fields.Datetime.now()
            late = overdue or bool(move.date and data['forecast_date'] > move.date)
            verdict = 'incoming_late' if late else 'incoming'
            fix = 'open_previous' if first.picking_id else False
            if overdue:
                message = _("%(product)s: waits for %(doc)s, which was due on %(date)s and has not arrived.",
                            product=product.display_name, doc=doc, date=self._date_text(data['forecast_date']))
                cause = _("There is no free stock now. Odoo counts %(doc)s to cover this line, but that receipt is "
                          "itself overdue, so the date Odoo shows is already past.", doc=doc)
                action = _("Chase %(doc)s with the vendor or the team receiving it, then give the customer a new "
                           "date.", doc=doc)
            else:
                message = (_("%(product)s: on the way, expected %(date)s, after the date it is needed, %(due)s.",
                             product=product.display_name, date=self._date_text(data['forecast_date']),
                             due=self._date_text(move.date)) if late else
                           _("%(product)s: on the way, expected %(date)s.", product=product.display_name,
                             date=self._date_text(data['forecast_date'])))
                cause = _("There is no free stock now. Odoo's forecast counts what is arriving (%(doc)s and others) "
                          "against the transfers before this one, and covers this line on %(date)s.",
                          doc=doc, date=self._date_text(data['forecast_date']))
                action = (_("Move the date, tell the customer, or speed up %(doc)s.", doc=doc) if late
                          else _("Wait for %(doc)s; Odoo reserves automatically when it is received.", doc=doc))
        elif ahead:
            verdict = 'held_by_earlier'
            message = _("%(product)s: all stock is reserved by transfers ahead of this one.",
                        product=product.display_name)
            cause = _("Those transfers are earlier or more urgent in Odoo's order, so keeping the stock for them "
                      "is correct. Nothing is on the way to cover this one as well.")
            action = _("Order or produce %(missing)s. If this one must go first, mark it urgent and take "
                       "the reservation from one of them.", missing=q(still))
            fix = 'take_reservation'
        else:
            verdict = 'short'
            message = _("%(product)s: %(missing)s missing, none free anywhere and nothing on the way.",
                        product=product.display_name, missing=q(still))
            rule = self.env['stock.warehouse.orderpoint'].sudo().search(
                [('product_id', '=', product.id), ('location_id', 'parent_of', source.id)], limit=1)
            cause = (_("The reordering rule on %(location)s (min %(min)s, max %(max)s) has not created an order "
                       "yet, or its order is not confirmed.", location=rule.location_id.display_name,
                       min=qty_text(rule.product_min_qty), max=qty_text(rule.product_max_qty)) if rule else
                     _("There is no reordering rule for this product here and no purchase or manufacturing order "
                       "is open for it, so nothing brings stock in."))
            action = _("Order or produce it (the cure orders it through Odoo's replenishment with the route and "
                       "vendor Odoo would use), or count the stock if you know it is there.")
            fix = 'order_now'

        # If you validate now
        if move.raw_material_production_id if 'raw_material_production_id' in move._fields else False:
            impact = _("Produce still works: Odoo consumes what is reserved or entered, and depending on the "
                       "bill of materials' consumption setting it warns or blocks when components are missing.")
        elif not picking:
            impact = _("The order cannot finish its stock step until the parts are reserved or entered.")
        elif nothing_reserved and not move.picked:
            impact = _("Odoo stops: nothing is reserved or entered on this transfer, so it says it cannot "
                       "validate a zero quantity transfer.")
        else:
            policy = ptype.create_backorder
            impact = {
                'never': _("Only what is reserved or entered moves; the rest of this line is cancelled, because "
                           "this operation type never creates backorders."),
                'always': _("Only what is reserved or entered moves; the rest goes to a new backorder."),
            }.get(policy, _("Only what is reserved or entered moves; Odoo asks whether the rest becomes a "
                            "backorder."))

        # Availability table
        ledger = [{'kind': 'this', 'label': _('Needed by %s', doc_word), 'picking_id': picking.id or False,
                   'reference': move.reference, 'date': move.date, 'priority': move.priority == '1',
                   'quantity': missing},
                  {'kind': 'on_hand', 'label': source.display_name, 'quantity': data['on_hand']}]
        for h in data['holders'][:12]:
            ledger.append({'kind': 'ahead' if h['ahead'] else 'behind', 'label': h['move'].location_id.display_name,
                           'picking_id': h['move'].picking_id.id, 'reference': h['move'].reference,
                           'date': h['move'].date, 'priority': h['move'].priority == '1', 'quantity': h['qty']})
        ledger.append({'kind': 'free', 'label': source.display_name, 'quantity': free})
        for i in data['incoming'][:8]:
            ledger.append({'kind': 'incoming', 'label': i['move'].location_dest_id.display_name,
                           'picking_id': i['move'].picking_id.id, 'reference': i['move'].reference,
                           'date': i['move'].date, 'quantity': i['qty']})
        for s in suggestions:
            if s['kind'] in ('warehouse', 'company'):
                ledger.append({'kind': 'elsewhere', 'label': s['location_name'], 'quantity': s['free_qty']})
        # Related transfers are the ones the fix acts on: later holders to take from, earlier holders when this
        # transfer must jump the line, or the receipts to wait for.
        if verdict == 'held_by_later':
            related = [h['move'].picking_id.id for h in behind if h['move'].picking_id]
        elif verdict == 'held_by_earlier':
            related = [h['move'].picking_id.id for h in ahead if h['move'].picking_id]
        elif verdict in ('incoming', 'incoming_late'):
            related = [i['move'].picking_id.id for i in data['incoming'] if i['move'].picking_id]
        else:
            related = [h['move'].picking_id.id for h in data['holders'] if h['move'].picking_id]
        return {
            'message': message, 'facts': '\n'.join(facts), 'cause': cause, 'impact': impact, 'action': action,
            'verdict': verdict, 'ledger': ledger, 'move_id': move.id, 'product_id': product.id,
            'location_id': source.id, 'related_picking_ids': list(dict.fromkeys(related)),
            'suggestions': suggestions, 'fix': fix, 'quantity': still if verdict == 'short' else missing,
        }

    def _stock_suggestions(self, product, source, company, limit=12):
        Quant = self.env['stock.quant'].sudo()
        groups = Quant._read_group(
            [('product_id', '=', product.id), ('location_id.usage', '=', 'internal')],
            ['location_id'], ['quantity:sum', 'reserved_quantity:sum'])
        warehouse = source.warehouse_id
        out = []
        for location, qty, reserved in groups:
            free = qty - reserved
            if product.uom_id.compare(free, 0) <= 0:
                continue
            if location.company_id and location.company_id != company:
                kind = 'other_company'
            elif location._child_of(source):
                kind = 'source'
            elif warehouse and location.warehouse_id == warehouse:
                kind = 'warehouse'
            else:
                kind = 'company'
            out.append({
                'location_id': location.id if kind != 'other_company' else False,
                'location_name': location.display_name,
                'company_name': location.company_id.name or '',
                'free_qty': free,
                'kind': kind,
            })
        out.sort(key=lambda s: (['source', 'warehouse', 'company', 'other_company'].index(s['kind']), -s['free_qty']))
        return out[:limit]

    def _check_negative_result(self, picking):
        res = []
        Quant = self.env['stock.quant'].sudo()
        for ml in picking.move_line_ids.filtered(
                lambda l: l.state not in ('done', 'cancel') and l.product_id.is_storable
                and l.location_id.usage == 'internal' and l.picked and l.uom_id.compare(l.quantity, 0) > 0):
            on_hand = sum(Quant._gather(ml.product_id, ml.location_id, lot_id=ml.lot_id, package_id=ml.package_id,
                                        owner_id=ml.owner_id, strict=True).mapped('quantity'))
            if ml.product_id.uom_id.compare(on_hand - ml.quantity_product_uom, 0) < 0:
                res.append({
                    'message': _("Moving %(qty)s of %(product)s out of %(location)s leaves %(left)s there. "
                                 "Odoo allows it, but the system will show negative stock until the "
                                 "difference is found.",
                                 qty=qty_text(ml.quantity_product_uom), product=ml.product_id.display_name,
                                 location=ml.location_id.display_name,
                                 left=qty_text(on_hand - ml.quantity_product_uom)),
                    'facts': _("On hand in %(location)s: %(on_hand)s. Leaving with this line: %(qty)s.",
                               location=ml.location_id.display_name, on_hand=qty_text(on_hand),
                               qty=qty_text(ml.quantity_product_uom)),
                    'move_line_id': ml.id, 'product_id': ml.product_id.id, 'location_id': ml.location_id.id,
                })
        return res

    def _check_company_mismatch(self, picking):
        res = []
        for records in (picking, picking.move_ids, picking.move_line_ids):
            try:
                records._check_company()
            except UserError as err:
                res.append({'message': _("Records from different companies are mixed on this transfer. "
                                         "Odoo says: %(error)s", error=err.args[0])})
                break
        return res

    def _check_archived(self, picking):
        res = []
        for move in self._open_moves(picking):
            if not move.product_id.active:
                res.append({'message': _("%(product)s is archived. Restore it, or remove it from the transfer.",
                                         product=move.product_id.display_name),
                            'move_id': move.id, 'product_id': move.product_id.id, 'fix': 'unarchive'})
        locations = (picking.location_id | picking.location_dest_id | picking.move_line_ids.location_id
                     | picking.move_line_ids.location_dest_id)
        for loc in locations.filtered(lambda l: not l.active):
            res.append({'message': _("Location %(location)s is archived but still used on this transfer.",
                                     location=loc.display_name), 'location_id': loc.id, 'fix': 'unarchive'})
        return res

    def _check_not_storable(self, picking):
        moves = self._open_moves(picking).filtered(lambda m: m.product_id.type == 'consu' and not m.product_id.is_storable)
        if not moves:
            return []
        return [{'message': _("%(products)s are not tracked in stock (Track Inventory is off). They are never "
                              "reserved and their quantity is not counted. That is fine for supplies; tick "
                              "Track Inventory on the product if you want stock counts.",
                              products=', '.join(moves.product_id[:6].mapped('display_name')))}]

    def _check_package_location(self, picking):
        res = []
        for ml in picking.move_line_ids.filtered(
                lambda l: l.state not in ('done', 'cancel') and l.package_id and l.package_id.location_id
                and l.package_id.location_id != l.location_id):
            res.append({
                'message': _("Package %(package)s is in %(where)s, but the line takes it from %(source)s.",
                             package=ml.package_id.name, where=ml.package_id.location_id.display_name,
                             source=ml.location_id.display_name),
                'move_line_id': ml.id, 'product_id': ml.product_id.id, 'fix': 'open_lines',
            })
        return res

    def _check_lot_valuation(self, picking):
        product_model = self.env['product.product']
        if 'lot_valuated' not in product_model._fields:
            return []
        ptype = picking.picking_type_id
        if ptype.use_create_lots or ptype.use_existing_lots:
            return []  # the lot check already reports missing lots on this operation type
        res = []
        for move in self._open_moves(picking).filtered(
                lambda m: m.product_id.lot_valuated and m.location_id.usage not in ('internal', 'transit')):
            if any(not ml.lot_id and not ml.lot_name for ml in move.move_line_ids):
                res.append({
                    'message': _("%(product)s is valued per lot, so every received unit needs a lot number.",
                                 product=move.product_id.display_name),
                    'move_id': move.id, 'product_id': move.product_id.id, 'fix': 'open_lines',
                })
        return res

    def _check_access(self, picking):
        user = self.env.user
        if user._is_superuser() or user.has_group('base.group_system'):
            return []
        missing = []
        labels = {'write': _('change'), 'create': _('create')}
        for records, operation in ((picking, 'write'), (picking.move_ids, 'write'), (picking.move_line_ids, 'write'),
                                   (self.env['stock.move.line'], 'create')):
            target = records if records else self.env[records._name]
            if not target.has_access(operation):
                missing.append('%s (%s)' % (self.env['ir.model']._get(records._name).name, labels[operation]))
        if missing:
            return [{'message': _("%(user)s is missing rights needed to validate: %(rights)s. Ask an administrator "
                                  "to add the right to the user's role, not to the single user.",
                                  user=user.name, rights=', '.join(missing))}]
        return []

    def _check_automations(self, picking):
        """Name only the automation rules whose filters match this transfer, its moves or its lines."""
        if 'base.automation' not in self.env:
            return []
        automations = self.env['base.automation'].sudo().search([
            ('model_name', 'in', ('stock.picking', 'stock.move', 'stock.move.line')),
            ('active', '=', True),
            ('trigger', 'not in', ('on_time', 'on_create')),
        ])
        records = {'stock.picking': picking, 'stock.move': picking.move_ids, 'stock.move.line': picking.move_line_ids}
        applying = []
        for rule in automations:
            target = records[rule.model_name]
            if not target:
                continue
            domain = rule.filter_domain or '[]'
            try:
                domain = safe_eval(domain, {'uid': self.env.uid, 'user': self.env.user}) if isinstance(domain, str) \
                    else domain
                matches = target.sudo().filtered_domain(domain) if domain else target
            except Exception:  # a filter we cannot read: name the rule, to be safe
                matches = target
            if matches:
                applying.append(rule)
        if not applying:
            return []
        trigger = dict(self.env['base.automation']._fields['trigger']._description_selection(self.env))
        return [{'message': _("%(count)s automation rule(s) apply to this transfer.", count=len(applying)),
                 'facts': '\n'.join('%s: %s' % (rule.name, trigger.get(rule.trigger, rule.trigger))
                                    for rule in applying[:10])}]

    def _check_phantom_reservation(self, picking):
        """Lines reserved on stock records that hold less than what is reserved on them."""
        res = []
        Quant = self.env['stock.quant'].sudo()
        lines = picking.move_line_ids.filtered(
            lambda ml: ml.state not in ('done', 'cancel') and not ml.picked and ml.quantity_product_uom > 0
            and not ml.move_id._should_bypass_reservation())
        seen = set()
        for ml in lines:
            key = (ml.product_id.id, ml.location_id.id, ml.lot_id.id, ml.package_id.id, ml.owner_id.id)
            if key in seen:
                continue
            seen.add(key)
            quants = Quant.search([('product_id', '=', ml.product_id.id), ('location_id', '=', ml.location_id.id),
                                   ('lot_id', '=', ml.lot_id.id or False), ('package_id', '=', ml.package_id.id or False),
                                   ('owner_id', '=', ml.owner_id.id or False)])
            on_hand = sum(quants.mapped('quantity'))
            reserved = sum(quants.mapped('reserved_quantity'))
            uom = ml.product_id.uom_id
            if uom.compare(reserved, on_hand) <= 0:
                continue
            res.append({
                'message': _("%(product)s: %(reserved)s reserved in %(location)s, but only %(on_hand)s is there.",
                             product=ml.product_id.display_name, reserved=qty_text(reserved),
                             location=ml.location_id.display_name, on_hand=qty_text(on_hand)),
                'facts': _("This line reserves %(line)s. All transfers together reserve %(reserved)s on a stock "
                           "record of %(on_hand)s%(lot)s.", line=qty_text(ml.quantity_product_uom),
                           reserved=qty_text(reserved), on_hand=qty_text(on_hand),
                           lot=(' (%s)' % ml.lot_id.name) if ml.lot_id else ''),
                'move_line_id': ml.id, 'move_id': ml.move_id.id, 'product_id': ml.product_id.id,
                'location_id': ml.location_id.id, 'lot_id': ml.lot_id.id, 'fix': 'repair_reservation',
            })
        return res

    def _check_quality_pending(self, picking):
        """Quality checks to do (quality_control): Validate opens them; only quality managers may skip them."""
        if 'check_ids' not in picking._fields:
            return []
        todo = picking.check_ids.filtered(lambda c: c.quality_state == 'none')
        if not todo:
            return []
        return [{
            'message': _("Quality checks to do before validation: %(count)s.", count=len(todo)),
            'facts': _("Checks to do: %(list)s.", list=', '.join(
                '%s, %s (%s)' % (c.point_id.title or c.title or c.name, c.product_id.display_name or '-', c.name)
                for c in todo[:8])),
        }]

    def _check_carrier_no_weight(self, picking):
        """With a carrier that creates labels, Odoo needs a weight to build the parcel."""
        carrier = picking.carrier_id if 'carrier_id' in picking._fields else False
        if (not carrier or carrier.integration_level != 'rate_and_ship' or picking.picking_type_code == 'incoming'
                or picking.carrier_tracking_ref or not picking.picking_type_id.print_label):
            return []
        if picking.move_line_ids.result_package_id:
            return []
        weight = sum(m.product_qty * m.product_id.weight for m in self._open_moves(picking))
        if weight:
            return []
        no_weight = self._open_moves(picking).product_id.filtered(lambda p: not p.weight)
        return [{
            'message': _("%(carrier)s needs a weight, and the products on this transfer have none.",
                         carrier=carrier.name),
            'facts': _("Products without a weight: %(list)s. No package on the lines.", list=', '.join(
                no_weight.mapped('display_name')[:8])),
        }]

    def _check_expired_lot(self, picking):
        """Lots past their expiration or removal date (product_expiry)."""
        if 'removal_date' not in self.env['stock.move.line']._fields:
            return []
        now = fields.Datetime.now()
        lines = picking.move_line_ids.filtered(lambda ml: ml.lot_id and ml.state not in ('done', 'cancel') and (
            getattr(ml.lot_id, 'product_expiry_alert', False) or (ml.removal_date and ml.removal_date <= now)))
        return [{
            'message': _("%(product)s: lot %(lot)s is past its expiration or removal date.",
                         product=ml.product_id.display_name, lot=ml.lot_id.name),
            'facts': _("Expiration date %(exp)s, removal date %(rem)s, quantity on the line %(qty)s.",
                       exp=self._date_text(ml.lot_id.expiration_date) or '-', rem=self._date_text(ml.removal_date) or '-',
                       qty=qty_text(ml.quantity)),
            'move_line_id': ml.id, 'move_id': ml.move_id.id, 'product_id': ml.product_id.id, 'lot_id': ml.lot_id.id,
            'fix': 'open_lines',
        } for ml in lines]

    def _check_ready_late(self, picking):
        """A transfer that is ready but left open past its date keeps its stock reserved and the customer waiting."""
        if picking.state != 'assigned' or not picking.scheduled_date:
            return []
        late_days = self._param('late_days', 1)
        days = (fields.Datetime.now() - picking.scheduled_date).days
        if days < late_days:
            return []
        kind = {'outgoing': _("delivery"), 'incoming': _("receipt")}.get(picking.picking_type_code, _("transfer"))
        return [{
            'message': _("Ready since %(date)s and still not validated: %(days)s days late.",
                         date=self._date_text(picking.scheduled_date), days=days),
            'facts': _("Every line is reserved. Scheduled %(date)s%(deadline)s. Responsible: %(user)s.",
                       date=self._date_text(picking.scheduled_date),
                       deadline=(_(", promised %s", self._date_text(picking.date_deadline))
                                 if picking.date_deadline else ''),
                       user=picking.user_id.name or _("nobody")),
            'cause': _("Nothing stops this %(kind)s: the goods are reserved. It was prepared but nobody validated "
                       "it, or it left without being validated in Odoo.", kind=kind),
            'impact': _("The stock stays reserved for it and cannot serve other orders, the forecast still counts it "
                        "as going out, and the on time figures drop every day it stays open."),
            'action': _("Validate it if the goods left; otherwise ship it today or give the customer a new date."),
        }]

    def _check_deadline_issue(self, picking):
        if picking.state in ('draft', 'done', 'cancel') or not picking.has_deadline_issue:
            return []
        return [{
            'message': _("Planned for %(date)s, after the date promised, %(deadline)s.",
                         date=self._date_text(picking.scheduled_date), deadline=self._date_text(picking.date_deadline)),
            'facts': _("Deadline %(deadline)s from %(origin)s; scheduled date %(date)s.",
                       deadline=self._date_text(picking.date_deadline), origin=picking.origin or _("the order"),
                       date=self._date_text(picking.scheduled_date)),
            'cause': _("The deadline comes from the order (the date promised to the customer or asked from the "
                       "vendor). The scheduled date was moved later, or the lead times Odoo counts do not fit in "
                       "the time promised."),
            'impact': _("The goods will arrive after the promised date unless the plan changes."),
            'action': _("Bring the scheduled date forward and prepare it earlier, or agree a new date and update "
                        "the deadline."),
        }]

    def _check_partial_pick(self, picking):
        moves = self._open_moves(picking)
        picked = moves.filtered('picked')
        if not picked or len(picked) == len(moves):
            return []
        rest = moves - picked
        policy = picking.picking_type_id.create_backorder
        if policy == 'never':
            after = _("They will be cancelled because this operation type never creates backorders.")
        elif policy == 'always':
            after = _("They will move to a new backorder.")
        else:
            after = _("Odoo will ask whether to create a backorder for them.")
        return [{'message': _("Only picked lines are validated. %(count)s line(s) are not picked: %(products)s. %(after)s",
                              count=len(rest), products=', '.join(rest.product_id[:6].mapped('display_name')),
                              after=after), 'fix': 'mark_picked'}]

    # ------------------------------------------------------------------
    # Rehearsal
    # ------------------------------------------------------------------
    @api.model
    def _rehearsal_watch_modules(self):
        """Apps outside Odoo that change what happens during validation."""
        modules = set()
        for model, methods in WATCHED_METHODS.items():
            if model not in self.env:
                continue
            for klass in type(self.env[model]).__mro__:
                module = getattr(klass, '_module', None)
                if module and any(name in vars(klass) for name in methods):
                    modules.add(module)
        modules.discard('prisma_inventory_doctor')
        odoo_roots = {os.path.dirname(get_module_path(name) or '') for name in ('base', 'stock')}
        foreign = []
        infos = self.env['ir.module.module'].sudo().search([('name', 'in', list(modules))])
        for info in infos:
            path = os.path.dirname(get_module_path(info.name) or '')
            if path in odoo_roots or info.license in ('OEEL-1', 'OPL-1') and info.author == 'Odoo S.A.':
                continue
            foreign.append(info.name)
        return sorted(foreign)

    @api.model
    def _rehearsal_allowed_modules(self):
        return {m.strip() for m in self._param('rehearsal_allowed', '').split(',') if m.strip()}

    def _rehearsal_findings(self, picking, checks):
        outcome = self._rehearse(picking)
        if outcome['status'] in ('ok', 'skipped_clean'):
            return []
        if outcome['status'] == 'skipped':
            return [{'code': 'rehearsal', 'severity': 'info',
                     'message': _("The validation rehearsal was skipped because these apps add their own steps to "
                                  "validation and may contact outside systems: %(apps)s. An Inventory administrator "
                                  "can allow them in Inventory Doctor settings.",
                                  apps=', '.join(outcome['modules']))}]
        if outcome['status'] == 'wizard':
            return [{'code': 'rehearsal', 'severity': 'info',
                     'message': _("Validation works and will ask one question first: %(name)s.", name=outcome['name'])}]
        error = outcome['error']
        lowered = error.lower()
        for fragment, code in KNOWN_ERRORS:
            if fragment in lowered and code in checks:
                titles = {c.code: c.name for c in self.env['prisma.doctor.check'].sudo().search([('code', '=', code)])}
                return [{'code': code, 'severity': 'blocker',
                         'message': _("Validation stops here: %(title)s.", title=titles.get(code, code)),
                         'facts': _("We ran the validation as a test and rolled it back. Odoo answered: "
                                    "\"%(error)s\" %(origin)s", error=error.strip(), origin=outcome['origin']).strip(),
                         'fix': 'open_lines'}]
        return [{'code': 'rehearsal', 'severity': 'blocker',
                 'message': _("Validation stops with this message: \"%(error)s\"",
                              error=error.strip().splitlines()[0][:200] if error.strip() else ''),
                 'facts': _("We ran the validation as a test and rolled it back. The answer was: \"%(error)s\" "
                            "%(origin)s", error=error.strip(), origin=outcome['origin']).strip()}]

    @api.model
    def _rehearse(self, picking):
        """Run the real validation inside a savepoint and always roll it back."""
        watch = self._rehearsal_watch_modules()
        blocked = [m for m in watch if m not in self._rehearsal_allowed_modules()]
        if blocked:
            return {'status': 'skipped', 'modules': blocked}
        cr = self.env.cr
        post_len = len(cr.postcommit._funcs)
        pre_len = len(cr.precommit._funcs)
        outcome = {'status': 'ok'}
        savepoint = cr.savepoint(flush=True)
        try:
            ctx = dict(self.env.context, prisma_doctor_rehearsal=True, skip_sms=True, tracking_disable=True,
                       mail_notrack=True, mail_create_nolog=True, skip_backorder=True,
                       picking_ids_not_to_backorder=[])
            result = picking.with_context(ctx).button_validate()
            if isinstance(result, dict) and result.get('type') == 'ir.actions.act_window':
                outcome = {'status': 'wizard', 'name': result.get('name') or result.get('res_model')}
        except (UserError, ValidationError, AccessError) as err:
            outcome = {'status': 'error', 'error': str(err.args[0] if err.args else err),
                       'origin': self._error_origin(err)}
        except Exception as err:  # unexpected errors are exactly what the rehearsal is for
            outcome = {'status': 'error', 'error': '%s: %s' % (type(err).__name__, err),
                       'origin': self._error_origin(err)}
        finally:
            savepoint.close(rollback=True)
            while len(cr.postcommit._funcs) > post_len:
                cr.postcommit._funcs.pop()
            while len(cr.precommit._funcs) > pre_len:
                cr.precommit._funcs.pop()
            self.env.invalidate_all()
        return outcome

    @api.model
    def _error_origin(self, err):
        """Name the most specific app in the traceback, ignoring Odoo's core and this app."""
        frames = traceback.extract_tb(err.__traceback__)
        found = []
        for frame in frames:
            path = frame.filename.replace('\\', '/')
            if '/addons/' in path:
                module = path.split('/addons/')[-1].split('/')[0]
                if module and module not in ('base', 'web', 'prisma_inventory_doctor'):
                    found.append(module)
        if not found:
            return ''
        module = found[-1]
        info = self.env['ir.module.module'].sudo().search([('name', '=', module)], limit=1)
        return _("It came from the app \"%(app)s\".", app=info.shortdesc or module)
