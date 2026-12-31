import logging

from odoo import _, api, fields, models
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)


class PrismaDoctorEngine(models.AbstractModel):
    _inherit = 'prisma.doctor.engine'

    @api.model
    def _apply_fix(self, finding, fix=None, **kwargs):
        fix = fix or finding.fix_id
        if not fix._user_allowed():
            raise UserError(_("You are not allowed to use this fix. An Inventory administrator can change this in "
                              "Inventory Doctor settings."))
        method = getattr(self, '_fix_%s' % fix.code, None)
        if not method:
            raise UserError(_("This fix is not available in this version."))
        log_vals = {
            'fix_id': fix.id,
            'picking_id': finding.picking_id.id,
            'product_id': finding.product_id.id,
            'check_id': finding.check_id.id,
            'company_id': finding.company_id.id,
        }
        if fix.code == 'take_from_location' and not kwargs.get('location'):
            location = finding.suggestion_ids.filtered(lambda s: s.kind in ('warehouse', 'company'))[:1].location_id
            return self._open_take_from_location(finding, location)
        picking = finding.picking_id
        scope = finding.scope
        company = finding.company_id
        Log = self.env['prisma.doctor.fix.log'].sudo()
        try:
            with self.env.cr.savepoint():
                action = method(finding, **kwargs)
        except UserError as err:
            Log.create(dict(log_vals, result='failed', note=str(err.args[0] if err.args else err)))
            raise
        if fix.changes_data:
            Log.create(dict(log_vals, result='done'))
            if picking:
                self.diagnose_pickings(picking, rehearse=False)
            elif scope in ('product', 'lot', 'location', 'order', 'setup'):
                self.scan_areas(company, areas=(scope,))
            if finding.exists() and finding.state == 'open' and not picking and scope == 'stock':
                finding.write({'state': 'solved', 'solved_on': fields.Datetime.now(), 'solved_by_id': self.env.uid})
        return action or self._reload_action(finding, picking)

    def _reload_action(self, finding, picking=None):
        picking = picking or (finding.exists() and finding.picking_id)
        if picking:
            return {
                'type': 'ir.actions.act_window',
                'res_model': 'stock.picking',
                'res_id': picking.id,
                'view_mode': 'form',
                'target': 'current',
            }
        return {'type': 'ir.actions.client', 'tag': 'soft_reload'}

    # Fixes that only open a screen ------------------------------------
    def _fix_open_lines(self, finding):
        move = finding.move_id or finding.move_line_id.move_id
        if move and move.state not in ('done', 'cancel'):
            return move.action_show_details()
        return self._reload_action(finding)

    def _fix_open_previous(self, finding):
        pickings = finding.related_picking_ids
        if len(pickings) == 1:
            return {'type': 'ir.actions.act_window', 'res_model': 'stock.picking', 'res_id': pickings.id,
                    'view_mode': 'form'}
        return finding.action_open_related()

    def _fix_open_record(self, finding):
        return finding.action_open_record() or self._reload_action(finding)

    # Fixes that change data -------------------------------------------
    def _fix_check_availability(self, finding):
        picking = finding.picking_id
        if not picking and finding.res_model in ('mrp.production', 'repair.order') and finding.res_id:
            record = self.env[finding.res_model].browse(finding.res_id).exists()
            if not record:
                raise UserError(_("This order no longer exists."))
            record.action_assign()
            return
        if picking.state == 'draft':
            picking.action_confirm()
        picking.action_assign()

    def _fix_rereserve(self, finding):
        picking = finding.picking_id
        picking.do_unreserve()
        picking.action_assign()

    def _fix_mark_picked(self, finding):
        moves = finding.picking_id.move_ids.filtered(lambda m: m.state not in ('done', 'cancel') and m.quantity)
        if not moves:
            raise UserError(_("No line has a quantity yet, so there is nothing to mark as picked."))
        moves.picked = True

    def _fix_round_quantities(self, finding):
        lines = finding.move_line_id or finding.picking_id.move_line_ids.filtered(
            lambda l: l.state not in ('done', 'cancel'))
        for line in lines:
            rounded = line.uom_id.round(line.quantity, rounding_method='HALF-UP')
            if rounded != line.quantity:
                line.quantity = rounded

    def _fix_unarchive(self, finding):
        if finding.product_id and not finding.product_id.active:
            finding.product_id.sudo().action_unarchive()
        if finding.location_id and not finding.location_id.active:
            finding.location_id.sudo().action_unarchive()

    def _fix_take_reservation(self, finding):
        """Free the stock held by later transfers and reserve it here first.

        The other transfers are reserved again afterwards, so they pick up
        whatever is still free.
        """
        move = finding.move_id
        if not move or move.state in ('done', 'cancel'):
            raise UserError(_("This line is no longer open."))
        picking = finding.picking_id
        holders = finding.related_picking_ids.filtered(lambda p: p.state not in ('done', 'cancel'))
        holder_moves = holders.move_ids.filtered(
            lambda m: m.product_id == move.product_id and m.state not in ('done', 'cancel') and not m.picked)
        if not holder_moves:
            raise UserError(_("The other transfers have already picked this product, so their reservation cannot be "
                              "taken. Take the stock from another location instead."))
        holder_moves._do_unreserve()
        move._action_assign()
        holder_moves._action_assign()
        picking.message_post(body=_("Inventory Doctor: reservation of %(product)s taken from %(others)s.",
                                    product=move.product_id.display_name,
                                    others=', '.join(holder_moves.picking_id.mapped('name'))))
        for other in holder_moves.picking_id:
            other.message_post(body=_("Inventory Doctor: reservation of %(product)s given to %(picking)s, then "
                                      "reserved again from what was left.",
                                      product=move.product_id.display_name, picking=picking.name))

    def _fix_take_from_location(self, finding, location=None):
        move = finding.move_id
        if not location:
            raise UserError(_("Choose the location to take the stock from."))
        if location.usage != 'internal' or location.company_id != move.company_id:
            raise UserError(_("Stock can only be taken from an internal location of the same company."))
        old = move.location_id
        move._do_unreserve()
        move.write({'location_id': location.id})
        move._action_assign()
        finding.picking_id.message_post(body=_("Inventory Doctor: %(product)s now taken from %(new)s instead of %(old)s.",
                                               product=move.product_id.display_name,
                                               new=location.display_name, old=old.display_name))

    def _open_take_from_location(self, finding, location):
        fix = self._fix('take_from_location')
        if not fix or not fix._user_allowed():
            raise UserError(_("You are not allowed to change where stock is taken from."))
        return {
            'type': 'ir.actions.act_window',
            'name': _('Take stock from another location'),
            'res_model': 'prisma.doctor.fix.location',
            'view_mode': 'form',
            'target': 'new',
            'context': {'default_finding_id': finding.id, 'default_location_id': location.id},
        }
