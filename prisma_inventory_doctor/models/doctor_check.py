from odoo import api, fields, models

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
        ('stock', 'Stock on hand'),
    ], required=True, default='transfer', readonly=True)
    severity = fields.Selection(SEVERITY, required=True, default='warning',
                                help="How the finding is shown. You can raise or lower it.")
    active = fields.Boolean(default=True, help="Untick to stop running this check.")
    sequence = fields.Integer(default=10)
    description = fields.Text(translate=True, help="What the check looks at, in plain words.")
    finding_ids = fields.One2many('prisma.doctor.finding', 'check_id')
    open_count = fields.Integer(compute='_compute_open_count', string='Open findings')
    color = fields.Integer(compute='_compute_open_count')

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

    def action_open_findings(self):
        self.ensure_one()
        action = self.env['ir.actions.act_window']._for_xml_id('prisma_inventory_doctor.action_doctor_finding')
        action['domain'] = [('check_id', '=', self.id)]
        action['context'] = {'search_default_open': 1}
        action['display_name'] = self.name
        return action


class PrismaDoctorFix(models.Model):
    _name = 'prisma.doctor.fix'
    _description = 'Inventory Doctor fix'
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
    _description = 'Inventory Doctor fix log'
    _order = 'id desc'

    fix_id = fields.Many2one('prisma.doctor.fix', required=True, ondelete='restrict', index=True)
    user_id = fields.Many2one('res.users', required=True, default=lambda self: self.env.user, ondelete='restrict')
    picking_id = fields.Many2one('stock.picking', string='Transfer', ondelete='set null', index=True)
    product_id = fields.Many2one('product.product', ondelete='set null')
    check_id = fields.Many2one('prisma.doctor.check', ondelete='set null')
    result = fields.Selection([('done', 'Done'), ('failed', 'Failed')], required=True)
    note = fields.Text()
    company_id = fields.Many2one('res.company', required=True, default=lambda self: self.env.company)
