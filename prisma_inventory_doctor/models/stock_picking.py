from markupsafe import Markup, escape

from odoo import _, api, fields, models, modules
from odoo.exceptions import UserError


class StockPicking(models.Model):
    _inherit = 'stock.picking'

    doctor_status = fields.Selection([
        ('ok', 'No problem found'),
        ('info', 'Notes only'),
        ('warning', 'Needs attention'),
        ('blocked', 'Blocked'),
    ], string='Doctor status', copy=False, index=True, readonly=True)
    doctor_checked_on = fields.Datetime('Last diagnosis', copy=False, readonly=True)
    doctor_summary = fields.Char('Doctor verdict', copy=False, readonly=True,
                                 help="How the transfer stands: the worst problem found, or why it is fine.")
    doctor_blocker_count = fields.Integer('Blockers', copy=False, readonly=True)
    doctor_age_bucket = fields.Selection([
        ('on_time', 'On time'),
        ('late', 'Late'),
        ('critical', 'Very late'),
    ], string='Age', copy=False, readonly=True)
    doctor_finding_ids = fields.One2many('prisma.doctor.finding', 'picking_id', string='Doctor findings',
                                         domain=[('state', '=', 'open')])
    doctor_open_count = fields.Integer(compute='_compute_doctor_open_count')
    doctor_show_banner = fields.Boolean(compute='_compute_doctor_show_banner')
    doctor_story = fields.Html(compute='_compute_doctor_story', sanitize=False, string='Transfer story')

    doctor_banner_html = fields.Html(compute='_compute_doctor_banner_html', sanitize=False)

    @api.depends('doctor_finding_ids')
    def _compute_doctor_open_count(self):
        for picking in self:
            picking.doctor_open_count = len(picking.doctor_finding_ids)

    @api.depends('doctor_finding_ids.message', 'doctor_finding_ids.severity')
    def _compute_doctor_banner_html(self):
        for picking in self:
            findings = picking.doctor_finding_ids.filtered(lambda f: f.severity in ('blocker', 'warning'))
            if not findings:
                picking.doctor_banner_html = False
                continue
            items = Markup('').join(
                Markup('<li><b>%s:</b> %s</li>') % (f.name, f.message) for f in findings[:6])
            more = len(findings) - 6
            tail = Markup('<li>%s</li>') % _("and %s more on the Doctor tab", more) if more > 0 else Markup('')
            picking.doctor_banner_html = Markup('<ul class="mb-0 ps-3">%s%s</ul>') % (items, tail)

    @api.depends_context('uid')
    @api.depends('doctor_status', 'state')
    def _compute_doctor_show_banner(self):
        enabled = self.env['prisma.doctor.engine']._param('banner', True)
        for picking in self:
            picking.doctor_show_banner = bool(
                enabled and picking.state not in ('done', 'cancel') and picking.doctor_status in ('blocked', 'warning'))

    def _doctor_age_bucket(self):
        self.ensure_one()
        engine = self.env['prisma.doctor.engine']
        late_days = engine._param('late_days', 1)
        critical_days = engine._param('critical_days', 7)
        reference = self.date_deadline or self.scheduled_date
        if not reference or self.state in ('done', 'cancel'):
            return 'on_time'
        days = (fields.Datetime.now() - reference).days
        if days >= critical_days:
            return 'critical'
        if days >= late_days:
            return 'late'
        return 'on_time'

    def action_doctor_diagnose(self):
        self.env['prisma.doctor.engine'].diagnose_pickings(self)
        self.env['prisma.doctor.case'].sudo()._rebuild(self.company_id)
        if len(self) == 1:
            return {
                'type': 'ir.actions.act_window',
                'res_model': 'stock.picking',
                'res_id': self.id,
                'view_mode': 'form',
                'target': 'current',
                'context': dict(self.env.context, prisma_doctor_open_tab=True),
            }
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _("Diagnosis done"),
                'message': _("%s transfers checked.", len(self)),
                'type': 'success',
                'next': {'type': 'ir.actions.client', 'tag': 'soft_reload'},
            },
        }

    def action_doctor_open_findings(self):
        action = self.env['ir.actions.act_window']._for_xml_id('prisma_inventory_doctor.action_doctor_finding')
        action['domain'] = [('picking_id', 'in', self.ids)]
        action['context'] = {'search_default_open': 1}
        return action

    def action_doctor_print(self):
        self.env['prisma.doctor.engine'].diagnose_pickings(self)
        return self.env.ref('prisma_inventory_doctor.action_report_doctor').report_action(self)

    @api.model
    def _cron_doctor_scan(self, force=False):
        # One cache for the whole scan: product figures and Odoo's valuation are computed once.
        self = self.with_context(prisma_doctor_stats_cache={})
        engine = self.env['prisma.doctor.engine']
        limit = engine._param('scan_limit', 500)
        domain = [('state', 'not in', ('done', 'cancel'))]
        ignored = engine._ignored_picking_types()
        if ignored:
            domain.append(('picking_type_id', 'not in', ignored))
        pickings = self.search(domain, order='doctor_checked_on asc nulls first, scheduled_date asc', limit=limit)
        for company in pickings.company_id:
            company_pickings = pickings.filtered(lambda p: p.company_id == company)
            engine.with_company(company).diagnose_pickings(company_pickings, rehearse=False)
            if not modules.module.current_test:
                self.env.cr.commit()  # keep progress if a later company fails
        companies = self.env['res.company'].search([])
        engine.scan_stock(companies)
        engine.scan_areas(companies, force=force)
        self.env['prisma.doctor.case'].sudo()._rebuild(companies)
        self.env['prisma.doctor.product.health'].sudo()._checkup(companies)
        self.env['prisma.doctor.vitals'].sudo()._store(companies)
        engine._send_alerts()
        return True

    # Transfer story -----------------------------------------------------
    @api.depends('move_ids', 'backorder_id', 'backorder_ids', 'return_ids', 'state')
    def _compute_doctor_story(self):
        for picking in self:
            picking.doctor_story = picking._doctor_build_story() if picking.id else False

    def _doctor_build_story(self):
        self.ensure_one()
        rows = []

        def link(record, label=None):
            return Markup('<a href="/odoo/action-stock.action_picking_tree_all/%s">%s</a>') % (
                record.id, label or record.name)

        if self.origin:
            rows.append((_("Created from"), escape(self.origin)))
        if self.backorder_id:
            rows.append((_("Backorder of"), link(self.backorder_id)))
        if self.backorder_ids:
            rows.append((_("Backorders made from it"), Markup(', ').join(link(p) for p in self.backorder_ids)))
        previous = self.move_ids.move_orig_ids.picking_id - self
        if previous:
            rows.append((_("Earlier steps"), Markup(', ').join(
                link(p, '%s (%s)' % (p.name, dict(p._fields['state']._description_selection(self.env))[p.state]))
                for p in previous)))
        following = self.move_ids.move_dest_ids.picking_id - self
        if following:
            rows.append((_("Next steps"), Markup(', ').join(
                link(p, '%s (%s)' % (p.name, dict(p._fields['state']._description_selection(self.env))[p.state]))
                for p in following)))
        if self.return_id:
            rows.append((_("Return of"), link(self.return_id)))
        if self.return_ids:
            rows.append((_("Returned by"), Markup(', ').join(link(p) for p in self.return_ids)))
        policy = dict(self.picking_type_id._fields['create_backorder']._description_selection(self.env)).get(
            self.picking_type_id.create_backorder)
        rows.append((_("Backorder rule"), escape(policy or '')))
        rows.append((_("Reservation"), escape(dict(
            self.picking_type_id._fields['reservation_method']._description_selection(self.env)).get(
            self.picking_type_id.reservation_method, ''))))
        def when(value):
            return fields.Datetime.to_string(fields.Datetime.context_timestamp(self, value))[:16] if value else ''

        rows.append((_("Created"), escape('%s, %s' % (when(self.create_date), self.create_uid.name or ''))))
        if self.scheduled_date:
            rows.append((_("Scheduled for"), escape(when(self.scheduled_date))))
        if self.date_deadline:
            rows.append((_("Deadline"), escape(when(self.date_deadline))))
        if self.user_id:
            rows.append((_("Responsible"), escape(self.user_id.name)))
        if self.doctor_checked_on:
            rows.append((_("Last diagnosis"), escape(when(self.doctor_checked_on))))
        body = Markup('<table class="table table-sm o_doctor_story">%s</table>') % Markup('').join(
            Markup('<tr><th class="w-25">%s</th><td>%s</td></tr>') % (label, value) for label, value in rows)
        return body

    # Hint on validation errors -----------------------------------------
    def button_validate(self):
        if self.env.context.get('prisma_doctor_rehearsal') or not self.env['prisma.doctor.engine']._param('error_hint', True):
            return super().button_validate()
        try:
            return super().button_validate()
        except UserError as err:
            if type(err) is not UserError or len(self) != 1:
                raise
            message = err.args[0] if err.args else ''
            hint = _("Tip: click Diagnose on this transfer to see the cause and a fix.")
            raise UserError('%s\n\n%s' % (message, hint)) from err

    def _send_confirmation_email(self):
        if self.env.context.get('prisma_doctor_rehearsal'):
            return
        return super()._send_confirmation_email()
