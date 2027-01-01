from markupsafe import Markup

from odoo import _, api, fields, models

PARAM = 'prisma_inventory_doctor.'


class ResConfigSettings(models.TransientModel):
    _inherit = 'res.config.settings'

    doctor_banner = fields.Boolean(
        'Show blockers on the transfer', config_parameter=PARAM + 'banner', default=True)
    doctor_error_hint = fields.Boolean(
        'Point to Diagnose in validation errors', config_parameter=PARAM + 'error_hint', default=True)
    doctor_rehearsal = fields.Boolean(
        'Test validation safely', config_parameter=PARAM + 'rehearsal', default=True)
    doctor_rehearsal_allowed = fields.Char(
        'Apps allowed during the test', config_parameter=PARAM + 'rehearsal_allowed')
    doctor_rehearsal_watch = fields.Char(
        'Apps that change validation', compute='_compute_doctor_rehearsal_watch')
    doctor_period_days = fields.Integer('Period analysed (days)', config_parameter=PARAM + 'period_days', default=90,
                                        help="Counts, use, scrap, deliveries and receipts of this many days.")
    doctor_dead_days = fields.Integer('Dead stock after (days)', config_parameter=PARAM + 'dead_days', default=180)
    doctor_slow_days = fields.Integer('Slow when stock lasts (days)', config_parameter=PARAM + 'slow_days', default=180)
    doctor_count_variance_min = fields.Integer('Repeated count corrections from', config_parameter=PARAM + 'count_variance_min',
                                               default=2)
    doctor_count_pending_days = fields.Integer(
        'Counts not applied after (days)', config_parameter=PARAM + 'count_pending_days', default=7)
    doctor_late_days = fields.Integer(
        'Late after (days)', config_parameter=PARAM + 'late_days', default=1)
    doctor_critical_days = fields.Integer(
        'Very late after (days)', config_parameter=PARAM + 'critical_days', default=7)
    doctor_scan_limit = fields.Integer(
        'Transfers per scheduled scan', config_parameter=PARAM + 'scan_limit', default=500)
    doctor_scan_active = fields.Boolean('Scheduled scan', compute='_compute_doctor_cron', readonly=False, store=True)
    doctor_scan_interval = fields.Integer('Every', compute='_compute_doctor_cron', readonly=False, store=True)
    doctor_scan_interval_type = fields.Selection(
        [('hours', 'Hours'), ('days', 'Days')], compute='_compute_doctor_cron', readonly=False, store=True)
    doctor_alert_mode = fields.Selection([
        ('none', 'No alerts'),
        ('activity', 'Activity on the transfer'),
        ('email', 'Daily email summary'),
    ], string='Alerts', config_parameter=PARAM + 'alert_mode', default='activity')
    doctor_alert_level = fields.Selection([
        ('late', 'Late and very late'),
        ('critical', 'Very late only'),
        ('all', 'Every blocked transfer'),
    ], string='Alert for', config_parameter=PARAM + 'alert_level', default='late')
    doctor_alert_user_id = fields.Many2one(
        'res.users', string='Alert when nobody is responsible', config_parameter=PARAM + 'alert_user_id',
        domain="[('share', '=', False)]")
    doctor_ignored_type_ids = fields.Many2many(
        'stock.picking.type', string='Operation types to skip', compute='_compute_doctor_ignored', readonly=False,
        store=True, relation='prisma_doctor_settings_type_rel')

    def _compute_doctor_rehearsal_watch(self):
        modules = self.env['prisma.doctor.engine']._rehearsal_watch_modules()
        for settings in self:
            settings.doctor_rehearsal_watch = ', '.join(modules) or _("None")

    def _doctor_cron(self):
        return self.env.ref('prisma_inventory_doctor.ir_cron_doctor_scan', raise_if_not_found=False)

    def _compute_doctor_cron(self):
        cron = self._doctor_cron().sudo() if self._doctor_cron() else None
        for settings in self:
            settings.doctor_scan_active = bool(cron and cron.active)
            settings.doctor_scan_interval = cron.interval_number if cron else 1
            settings.doctor_scan_interval_type = cron.interval_type if cron and cron.interval_type in ('hours', 'days') else 'hours'

    def _compute_doctor_ignored(self):
        ids = self.env['prisma.doctor.engine']._ignored_picking_types()
        types = self.env['stock.picking.type'].browse(ids).exists()
        for settings in self:
            settings.doctor_ignored_type_ids = types

    def set_values(self):
        super().set_values()
        if not self.env.user.has_group('stock.group_stock_manager'):
            return
        icp = self.env['ir.config_parameter'].sudo()
        icp.set_str(PARAM + 'ignored_type_ids', ','.join(str(i) for i in self.doctor_ignored_type_ids.ids))
        cron = self._doctor_cron()
        if cron:
            cron.sudo().write({
                'active': self.doctor_scan_active,
                'interval_number': max(self.doctor_scan_interval or 1, 1),
                'interval_type': self.doctor_scan_interval_type or 'hours',
            })

    def action_doctor_open_checks(self):
        return self.env['ir.actions.act_window']._for_xml_id('prisma_inventory_doctor.action_doctor_check')

    def action_doctor_open_fixes(self):
        return self.env['ir.actions.act_window']._for_xml_id('prisma_inventory_doctor.action_doctor_fix')

    def action_doctor_open_channels(self):
        return self.env['ir.actions.act_window']._for_xml_id('prisma_inventory_doctor.action_doctor_channel')

    def action_doctor_allow_watched(self):
        self.ensure_one()
        modules = self.env['prisma.doctor.engine']._rehearsal_watch_modules()
        self.doctor_rehearsal_allowed = ','.join(modules)
        return self.execute()


class PrismaDoctorEngine(models.AbstractModel):
    _inherit = 'prisma.doctor.engine'

    @api.model
    def _send_alerts(self):
        mode = self._param('alert_mode', 'activity')
        if mode == 'none':
            return
        level = self._param('alert_level', 'late')
        buckets = {'late': ('late', 'critical'), 'critical': ('critical',), 'all': ('on_time', 'late', 'critical')}[level]
        pickings = self.env['stock.picking'].sudo().search([
            ('doctor_status', '=', 'blocked'), ('state', 'not in', ('done', 'cancel')),
            ('doctor_age_bucket', 'in', buckets)])
        fallback = self.env['res.users'].sudo().browse(self._param('alert_user_id', 0)).exists()
        if mode == 'activity':
            activity_type = self.env.ref('mail.mail_activity_data_todo', raise_if_not_found=False)
            summary = _("Inventory Doctor: transfer is blocked")
            for picking in pickings:
                user = picking.user_id or fallback
                if not user or not activity_type:
                    continue
                if picking.activity_ids.filtered(lambda a: a.summary == summary):
                    continue
                reasons = picking.doctor_finding_ids.filtered(lambda f: f.severity == 'blocker')
                picking.activity_schedule(
                    activity_type_id=activity_type.id, user_id=user.id, summary=summary,
                    note=Markup('<br/>').join(reasons.mapped('message')[:5]))
        elif mode == 'email' and pickings and fallback.email:
            icp = self.env['ir.config_parameter'].sudo()
            today = fields.Date.to_string(fields.Date.context_today(self))
            if icp.get_str(PARAM + 'last_email_day') == today:
                return
            icp.set_str(PARAM + 'last_email_day', today)
            rows = Markup('').join(
                Markup('<tr><td>%s</td><td>%s</td><td>%s</td></tr>') % (
                    p.name, p.picking_type_id.display_name,
                    '; '.join(p.doctor_finding_ids.filtered(lambda f: f.severity == 'blocker').mapped('name')))
                for p in pickings[:200])
            body = Markup('<p>%s</p><table border="1" cellpadding="4" style="border-collapse:collapse">'
                          '<tr><th>%s</th><th>%s</th><th>%s</th></tr>%s</table>') % (
                _("%s transfers are blocked.", len(pickings)), _("Transfer"), _("Operation"), _("Why"), rows)
            self.env['mail.mail'].sudo().create({
                'subject': _("Inventory Doctor: %s blocked transfers", len(pickings)),
                'email_to': fallback.email,
                'body_html': body,
                'auto_delete': True,
            })
