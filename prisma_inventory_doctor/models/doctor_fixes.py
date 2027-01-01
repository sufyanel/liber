import logging

from odoo import _, api, fields, models
from odoo.exceptions import RedirectWarning, UserError, ValidationError

from .doctor_engine import qty_text

# Cures after which the finding is solved as such, even before the next scan looks again.
# Cures that only start a treatment (a count to apply, scrap orders to validate) leave the finding open.
SELF_SOLVING_CURES = ('clear_count', 'set_vendor_lead', 'raise_minimum', 'allow_existing_lots',
                      'reserve_at_confirm', 'validate_landed_cost')

_logger = logging.getLogger(__name__)


class PrismaDoctorEngine(models.AbstractModel):
    _inherit = 'prisma.doctor.engine'

    @api.model
    def _apply_fix(self, finding, fix=None, rescan=True, case=None, **kwargs):
        fix = fix or finding.fix_id
        if not fix._user_allowed():
            raise UserError(_("You are not allowed to use this cure. An Inventory administrator can change this in "
                              "Inventory Doctor settings, Cures."))
        method = getattr(self, '_fix_%s' % fix.code, None)
        if not method:
            raise UserError(_("This cure is not available in this version."))
        log_vals = {
            'fix_id': fix.id,
            'picking_id': finding.picking_id.id,
            'product_id': finding.product_id.id,
            'check_id': finding.check_id.id,
            'company_id': finding.company_id.id,
            'case_id': (case or finding.case_id).id,
        }
        if fix.code == 'take_from_location' and not kwargs.get('location'):
            location = finding.suggestion_ids.filtered(lambda s: s.kind in ('warehouse', 'company'))[:1].location_id
            return self._open_take_from_location(finding, location)
        picking = finding.picking_id
        Log = self.env['prisma.doctor.fix.log'].sudo()
        try:
            with self.env.cr.savepoint():
                action = method(finding, **kwargs)
        except (UserError, ValidationError) as err:
            Log.create(dict(log_vals, result='failed', note=str(err.args[0] if err.args else err)))
            raise
        if fix.changes_data:
            Log.create(dict(log_vals, result='done'))
            if finding.exists() and finding.state == 'open' and fix.code in SELF_SOLVING_CURES:
                finding.write({'state': 'solved', 'solved_on': fields.Datetime.now(), 'solved_by_id': self.env.uid})
            if rescan:
                self._after_cure(finding, finding.company_id)
        return action or self._reload_action(finding, picking)

    @api.model
    def _apply_fix_batch(self, findings, case=None):
        """Run the cure of each finding; a failure on one record never stops the others."""
        done = failed = 0
        errors = []
        for finding in findings:
            if not finding.exists() or finding.state != 'open':
                continue
            try:
                self._apply_fix(finding, rescan=False, case=case)
                done += 1
            except (UserError, ValidationError) as err:
                failed += 1
                errors.append(str(err.args[0] if err.args else err))
        return done, failed, errors

    @api.model
    def _after_cure(self, findings, companies):
        """Check again what a cure touched, so the problem list shows the result at once."""
        findings = findings.exists()
        pickings = findings.picking_id.filtered(lambda p: p.state not in ('done', 'cancel'))
        related = findings.related_picking_ids.filtered(lambda p: p.state not in ('done', 'cancel'))
        if pickings or related:
            self.diagnose_pickings(pickings | related, rehearse=False)
        for picking in findings.picking_id.filtered(lambda p: p.state in ('done', 'cancel')):
            self.diagnose_pickings(picking, rehearse=False)
        scopes = set(findings.mapped('scope')) - {'transfer'}
        companies = companies or findings.company_id
        if 'stock' in scopes:
            self.scan_stock(companies)
        areas = tuple(a for a in ('product', 'valuation', 'lot', 'location', 'order', 'setup') if a in scopes)
        if areas:
            self.scan_areas(companies, areas=areas)
        self.env['prisma.doctor.case'].sudo()._rebuild(companies)
        return True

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
        if picking.state in ('done', 'cancel'):
            raise UserError(_("%s is already done or cancelled.", picking.name))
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

    # ------------------------------------------------------------------
    # Cures that use Odoo's own tools
    # ------------------------------------------------------------------
    def _finding_quants(self, finding):
        Quant = self.env['stock.quant']
        if finding.quant_id.exists():
            return finding.quant_id
        domain = [('product_id', '=', finding.product_id.id), ('location_id.usage', 'in', ('internal', 'transit'))]
        if finding.location_id:
            domain.append(('location_id', '=', finding.location_id.id))
        if finding.lot_id:
            domain.append(('lot_id', '=', finding.lot_id.id))
        if finding.company_id:
            domain.append(('company_id', '=', finding.company_id.id))
        return Quant.search(domain) if finding.product_id else Quant

    def _fix_request_count(self, finding):
        """Plan a count with Odoo's Request a Count: the stock appears in Physical Inventory for today."""
        quants = self._finding_quants(finding)
        if not quants:
            raise UserError(_("There is no stock record to count for %s.", finding.product_id.display_name or
                              finding.name))
        user = self.env.user if self.env.user.has_group('stock.group_stock_user') else False
        wizard = self.env['stock.request.count'].create({
            'quant_ids': [(6, 0, quants.ids)], 'inventory_date': fields.Date.context_today(self),
            'user_id': user.id if user else False})
        wizard.action_request_count()

    def _fix_merge_quants(self, finding):
        """Run Odoo's own stock record cleaning: merge duplicates and remove empty records."""
        self.env['stock.quant'].sudo()._quant_tasks()

    def _fix_clear_count(self, finding):
        """Clear a counted quantity that later moves made wrong, so it is counted again."""
        quants = self._finding_quants(finding).filtered('inventory_quantity_set')
        if not quants:
            raise UserError(_("No counted quantity is waiting on this stock any more."))
        quants.action_clear_inventory_quantity()

    def _replenish_target(self, finding):
        product = finding.product_id
        if not product:
            raise UserError(_("This problem is not linked to a product."))
        Orderpoint = self.env['stock.warehouse.orderpoint']
        if finding.res_model == 'stock.warehouse.orderpoint' and finding.res_id:
            orderpoint = Orderpoint.browse(finding.res_id).exists()
            if orderpoint:
                return orderpoint
        location = finding.location_id
        warehouse = location.warehouse_id if location else False
        if finding.move_id:
            warehouse = finding.move_id.location_id.warehouse_id or warehouse
        domain = [('product_id', '=', product.id), ('company_id', '=', finding.company_id.id)]
        if warehouse:
            domain.append(('warehouse_id', '=', warehouse.id))
        orderpoint = Orderpoint.search(domain, limit=1)
        if orderpoint:
            return orderpoint
        warehouse = warehouse or self.env['stock.warehouse'].search(
            [('company_id', '=', finding.company_id.id)], limit=1)
        if not warehouse:
            raise UserError(_("No warehouse found to replenish %s.", product.display_name))
        return Orderpoint.with_company(finding.company_id).create({
            'product_id': product.id, 'warehouse_id': warehouse.id, 'location_id': warehouse.lot_stock_id.id,
            'trigger': 'manual', 'product_min_qty': 0.0, 'product_max_qty': 0.0,
            'company_id': finding.company_id.id,
        })

    def _fix_order_now(self, finding):
        """Order what is missing through Odoo's replenishment, with the route and vendor Odoo would use."""
        orderpoint = self._replenish_target(finding)
        orderpoint._compute_qty_to_order_computed()
        needed = finding.quantity or 0.0
        if orderpoint.qty_to_order <= 0 and needed > 0:
            orderpoint.qty_to_order_manual = needed
        if orderpoint.qty_to_order <= 0:
            raise UserError(_("%s needs nothing more: what is on hand and on the way covers the demand.",
                              orderpoint.product_id.display_name))
        try:
            orderpoint.action_replenish()
        except RedirectWarning as err:
            raise UserError(_("Odoo could not order %(product)s: %(reason)s",
                              product=orderpoint.product_id.display_name, reason=err.args[0])) from err

    def _fix_relaunch(self, finding):
        """Create the missing delivery or receipt of a confirmed order, the way Odoo does when it is confirmed."""
        if finding.res_model == 'sale.order.line':
            lines = self.env['sale.order.line'].browse(finding.res_id).exists()
        elif finding.res_model == 'sale.order':
            lines = self.env['sale.order'].browse(finding.res_id).exists().order_line
        elif finding.res_model == 'purchase.order.line':
            lines = self.env['purchase.order.line'].browse(finding.res_id).exists()
        elif finding.res_model == 'purchase.order':
            lines = self.env['purchase.order'].browse(finding.res_id).exists().order_line
        else:
            raise UserError(_("This cure works on sales and purchase orders only."))
        if not lines:
            raise UserError(_("The order no longer exists."))
        if lines._name == 'sale.order.line':
            lines._action_launch_stock_rule()
        else:
            lines.order_id._create_picking()

    def _fix_prepare_scrap(self, finding):
        """Prepare scrap orders for expired lots; they stay in draft for someone to check and validate."""
        quants = self._finding_quants(finding).filtered(lambda q: q.quantity > 0)
        if not quants:
            raise UserError(_("There is no expired stock left to scrap."))
        Scrap = self.env['stock.scrap']
        for quant in quants:
            Scrap.create({
                'product_id': quant.product_id.id, 'lot_id': quant.lot_id.id, 'location_id': quant.location_id.id,
                'package_id': quant.package_id.id, 'owner_id': quant.owner_id.id, 'scrap_qty': quant.quantity,
                'product_uom_id': quant.product_uom_id.id, 'company_id': quant.company_id.id,
                'origin': _("Inventory Doctor: lot past its removal date"),
            })

    def _fix_allow_existing_lots(self, finding):
        ptype = self.env['stock.picking.type'].browse(finding.res_id).exists()
        if not ptype:
            raise UserError(_("The operation type no longer exists."))
        ptype.use_existing_lots = True

    def _fix_reserve_at_confirm(self, finding):
        ptype = self.env['stock.picking.type'].browse(finding.res_id).exists()
        if not ptype:
            raise UserError(_("The operation type no longer exists."))
        ptype.reservation_method = 'at_confirm'

    def _fix_set_vendor_lead(self, finding):
        """Set the vendor lead time to what the receipts really took."""
        days = int(round(finding.cure_value or 0))
        if days <= 0:
            raise UserError(_("There is no measured lead time to use."))
        infos = self.env['product.supplierinfo'].search([
            ('partner_id', '=', finding.res_id), ('company_id', 'in', (False, finding.company_id.id))]) \
            if finding.res_model == 'res.partner' else self.env['product.supplierinfo']
        infos = infos.filtered(lambda i: i.delay < days)
        if not infos:
            raise UserError(_("The vendor lead times are already %s days or more.", days))
        infos.write({'delay': days})

    def _fix_raise_minimum(self, finding):
        orderpoint = self.env['stock.warehouse.orderpoint'].browse(finding.res_id).exists() \
            if finding.res_model == 'stock.warehouse.orderpoint' else False
        minimum = finding.cure_value or 0.0
        if not orderpoint or minimum <= 0:
            raise UserError(_("There is no reordering rule or new minimum to set."))
        vals = {'product_min_qty': minimum}
        if orderpoint.product_max_qty < minimum:
            vals['product_max_qty'] = minimum
        orderpoint.write(vals)

    def _fix_validate_landed_cost(self, finding):
        cost = self.env['stock.landed.cost'].browse(finding.res_id).exists() \
            if finding.res_model == 'stock.landed.cost' else False
        if not cost or cost.state != 'draft':
            raise UserError(_("The landed cost is no longer in draft."))
        cost.button_validate()

    def _fix_assign_previous(self, finding):
        """Reserve the earlier steps this transfer waits for."""
        previous = finding.related_picking_ids.filtered(lambda p: p.state in ('confirmed', 'waiting', 'assigned'))
        if not previous:
            raise UserError(_("The earlier steps are done, cancelled or still drafts."))
        previous.action_assign()

    def _fix_use_stock(self, finding):
        """Let a Make to Order line take the stock on hand instead of waiting for its own order."""
        move = finding.move_id
        if not move or move.state in ('done', 'cancel'):
            raise UserError(_("This line is no longer open."))
        waiting_for = move.move_orig_ids.filtered(lambda m: m.state not in ('done', 'cancel'))
        move.write({'move_orig_ids': [(3, m.id) for m in waiting_for], 'procure_method': 'make_to_stock'})
        move._action_assign()
        if move.picking_id:
            move.picking_id.message_post(body=_(
                "Inventory Doctor: %(product)s now takes stock on hand instead of waiting for %(docs)s, which stays "
                "open and will bring stock in.", product=move.product_id.display_name,
                docs=', '.join(waiting_for.mapped(lambda m: m.reference or m.display_name))))

    def _fix_generate_lots(self, finding):
        """Give the received goods lot or serial numbers from the product's own sequence, as Odoo's Generate does."""
        move = finding.move_id or finding.move_line_id.move_id
        if not move or move.state in ('done', 'cancel'):
            raise UserError(_("This line is no longer open."))
        ptype = move.picking_type_id
        if not ptype.use_create_lots or move.location_id.usage in ('internal', 'transit'):
            raise UserError(_("Numbers can only be generated on receipts whose operation type creates new lots."))
        product = move.product_id
        company = move.company_id
        sequence = product.lot_sequence_id
        open_lines = move.move_line_ids.filtered(lambda l: not l.lot_id and not l.lot_name)
        if product.tracking == 'lot':
            name = sequence.next_by_id() if sequence else self.env['ir.sequence'].next_by_code('stock.lot.serial')
            if not open_lines:
                move.quantity = move.product_uom_qty
                open_lines = move.move_line_ids.filtered(lambda l: not l.lot_id and not l.lot_name)
            open_lines.write({'lot_name': name})
        elif product.tracking == 'serial':
            missing = move.product_qty - sum(move.move_line_ids.filtered(
                lambda l: l.lot_id or l.lot_name).mapped('quantity_product_uom'))
            count = int(round(missing))
            if count <= 0 or abs(missing - count) > 0.0001:
                raise UserError(_("Serial numbers need whole units; %s are missing.", qty_text(missing)))
            first = self.env['stock.lot']._get_next_serial(company, product) or (
                sequence.next_by_id() if sequence else self.env['ir.sequence'].next_by_code('stock.lot.serial'))
            open_lines.unlink()
            move._generate_serial_numbers(first, next_serial_count=count)
        else:
            raise UserError(_("%s is not tracked by lots or serial numbers.", product.display_name))
        if move.picking_id:
            move.picking_id.message_post(body=_("Inventory Doctor: numbers generated for %s.", product.display_name))
