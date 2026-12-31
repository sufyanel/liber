import logging
import os
import traceback
from collections import defaultdict

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.modules import get_module_path
from odoo.tools import float_is_zero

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
        return {check.code: check for check in checks}

    @api.model
    def _fix(self, code):
        return self.env['prisma.doctor.fix'].sudo().search([('code', '=', code)], limit=1)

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
                results += self._rehearsal_findings(picking, checks)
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
            fix = res.get('fix') and self._fix(res['fix'])
            vals['fix_id'] = fix.id if fix and fix.active else False
            key = self._finding_key_from_vals(vals)
            if key in ignored_keys:
                continue
            existing = open_by_key.pop(key, None)
            if existing:
                # Same problem as last time: refresh it, keep the date it was first seen.
                existing.suggestion_ids.unlink()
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
            'doctor_status': status,
            'doctor_checked_on': now,
            'doctor_blocker_count': blockers,
            'doctor_age_bucket': picking._doctor_age_bucket(),
        })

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
                res['code'] = code
            results += found
        return results

    def _prec(self):
        return self.env['decimal.precision'].precision_get('Product Unit')

    def _open_moves(self, picking):
        return picking.move_ids.filtered(lambda m: m.state not in ('done', 'cancel'))

    def _check_draft(self, picking):
        if picking.state == 'draft':
            return [{'message': _("This transfer is still a draft. Validate will first confirm it, "
                                  "which also tries to reserve the products.")}]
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
        for ml in self._lines_to_check_for_lots(picking).filtered(lambda l: not l.lot_id and not l.lot_name):
            kind = _('serial number') if ml.product_id.tracking == 'serial' else _('lot number')
            res.append({
                'message': _("%(product)s is tracked, so each line needs a %(kind)s before validation. "
                             "Open the line details and enter or scan it.",
                             product=ml.product_id.display_name, kind=kind),
                'move_line_id': ml.id, 'move_id': ml.move_id.id, 'product_id': ml.product_id.id,
                'fix': 'open_lines',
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
                    'move_id': move.id, 'product_id': move.product_id.id, 'fix': 'open_lines',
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
                    'message': _("%(product)s has a quantity of %(qty)s %(uom)s, which does not fit the rounding "
                                 "of the unit %(uom)s. Odoo refuses quantities with more decimals than the unit allows. "
                                 "Rounded it would be %(rounded)s.",
                                 product=ml.product_id.display_name, qty=qty_text(ml.quantity), uom=ml.uom_id.name,
                                 rounded=rounded),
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
        for move in self._open_moves(picking):
            previous = move.move_orig_ids.filtered(lambda m: m.state not in ('done', 'cancel'))
            if not previous:
                continue
            pickings = previous.picking_id
            others = previous.filtered(lambda m: not m.picking_id)
            names = pickings.mapped('name') + [m.reference or m.display_name for m in others]
            res.append({
                'message': _("%(product)s waits for an earlier step: %(steps)s. It becomes available once that "
                             "step is done. Process the earlier step first, or change the reservation if this "
                             "transfer must leave now.",
                             product=move.product_id.display_name, steps=', '.join(names)),
                'move_id': move.id, 'product_id': move.product_id.id,
                'related_picking_ids': pickings.ids, 'fix': 'open_previous',
            })
        return res

    def _check_not_enough_stock(self, picking):
        res = []
        if picking.state == 'draft':
            return res
        Quant = self.env['stock.quant'].sudo()
        for move in self._open_moves(picking):
            if move._should_bypass_reservation() or move.move_orig_ids.filtered(lambda m: m.state not in ('done', 'cancel')):
                continue
            missing = move.product_qty - sum(move.move_line_ids.mapped('quantity_product_uom'))
            uom = move.product_id.uom_id
            if uom.compare(missing, 0) <= 0:
                continue
            product = move.product_id
            source = move.location_id
            free_here = Quant._get_available_quantity(product, source)
            holders = self.env['stock.move.line'].sudo().search([
                ('product_id', '=', product.id),
                ('location_id', 'child_of', source.id),
                ('state', 'not in', ('done', 'cancel')),
                ('quantity_product_uom', '>', 0),
                ('picking_id', '!=', picking.id),
            ])
            holder_pickings = holders.picking_id
            suggestions = self._stock_suggestions(product, source, picking.company_id)
            method = picking.picking_type_id.reservation_method
            if uom.compare(free_here, 0) > 0:
                if method == 'manual':
                    why = _("Reservation is manual on %(type)s, so nothing is reserved until someone clicks "
                            "Check Availability.", type=picking.picking_type_id.display_name)
                elif method == 'by_date' and move.reservation_date and move.reservation_date > fields.Date.context_today(self):
                    why = _("Reservation is set to happen on %(date)s for this operation type, so it has not "
                            "been reserved yet.", date=move.reservation_date)
                else:
                    why = _("Stock arrived after this transfer was confirmed, and nobody reserved it again.")
                message = _("%(product)s: %(missing)s %(uom)s still to reserve and %(free)s %(uom)s are free in "
                            "%(source)s. %(why)s Click Check Availability to reserve it.",
                            product=product.display_name, missing=qty_text(missing), uom=uom.name,
                            free=qty_text(free_here), source=source.display_name, why=why)
                fix = 'check_availability'
            else:
                parts = [_("%(product)s: %(missing)s %(uom)s cannot be reserved because there is no free stock in "
                           "%(source)s.", product=product.display_name, missing=qty_text(missing),
                           uom=uom.name, source=source.display_name)]
                if holder_pickings:
                    parts.append(_("Stock there is held by %(names)s.",
                                   names=', '.join(holder_pickings[:8].mapped('name'))))
                if suggestions:
                    places = ', '.join('%s (%s)' % (s['location_name'], qty_text(s['free_qty'])) for s in suggestions[:3])
                    parts.append(_("Free stock is in: %(places)s.", places=places))
                else:
                    parts.append(_("No free stock was found anywhere. Receive or produce it first."))
                message = ' '.join(parts)
                takeable = [s for s in suggestions if s['kind'] in ('warehouse', 'company')]
                fix = 'take_from_location' if takeable else 'take_reservation' if holder_pickings else False
            res.append({
                'message': message, 'move_id': move.id, 'product_id': product.id, 'location_id': source.id,
                'related_picking_ids': holder_pickings.ids, 'suggestions': suggestions, 'fix': fix,
            })
        return res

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
        if 'base.automation' not in self.env:
            return []
        automations = self.env['base.automation'].sudo().search([
            ('model_name', 'in', ('stock.picking', 'stock.move', 'stock.move.line')),
            ('active', '=', True),
            ('trigger', 'not in', ('on_time', 'on_create')),
        ])
        if not automations:
            return []
        return [{'message': _("These automation rules run when this transfer changes and can stop validation "
                              "if they fail: %(names)s.", names=', '.join(automations.mapped('name')))}]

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
                return [{'code': code, 'severity': 'blocker',
                         'message': _("A test validation was stopped. Odoo says: %(error)s %(origin)s",
                                      error=error.strip(), origin=outcome['origin']).strip(),
                         'fix': 'open_lines'}]
        return [{'code': 'rehearsal', 'severity': 'blocker',
                 'message': _("A test validation was stopped. The message was: %(error)s %(origin)s",
                              error=error.strip(), origin=outcome['origin']).strip()}]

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
