from odoo import _, api, fields, models
from odoo.exceptions import UserError

from .doctor_check import SEVERITY


class PrismaDoctorFinding(models.Model):
    _name = 'prisma.doctor.finding'
    _description = 'Inventory Doctor finding'
    _order = 'severity_rank, id'
    _rec_name = 'name'

    name = fields.Char(compute='_compute_name', store=True)
    check_id = fields.Many2one('prisma.doctor.check', required=True, ondelete='cascade', index=True)
    scope = fields.Selection(related='check_id.scope', store=True)
    severity = fields.Selection(SEVERITY, required=True)
    severity_rank = fields.Integer(compute='_compute_severity_rank', store=True)
    message = fields.Text(required=True)
    state = fields.Selection([
        ('open', 'Open'),
        ('solved', 'Solved'),
        ('ignored', 'Ignored'),
    ], default='open', required=True, index=True)
    picking_id = fields.Many2one('stock.picking', string='Transfer', ondelete='cascade', index=True)
    picking_type_id = fields.Many2one(related='picking_id.picking_type_id', store=True)
    move_id = fields.Many2one('stock.move', ondelete='cascade')
    move_line_id = fields.Many2one('stock.move.line', ondelete='cascade')
    product_id = fields.Many2one('product.product', ondelete='cascade', index=True)
    location_id = fields.Many2one('stock.location', ondelete='cascade')
    lot_id = fields.Many2one('stock.lot', ondelete='cascade')
    quant_id = fields.Many2one('stock.quant', ondelete='cascade')
    related_picking_ids = fields.Many2many('stock.picking', 'prisma_doctor_finding_picking_rel',
                                           'finding_id', 'picking_id', string='Related transfers')
    suggestion_ids = fields.One2many('prisma.doctor.suggestion', 'finding_id', string='Where the stock is')
    fix_id = fields.Many2one('prisma.doctor.fix', ondelete='set null')
    fix_allowed = fields.Boolean(compute='_compute_fix_allowed')
    fix_needs_confirmation = fields.Boolean(related='fix_id.needs_confirmation')
    company_id = fields.Many2one('res.company', required=True, default=lambda self: self.env.company, index=True)
    found_on = fields.Datetime(default=fields.Datetime.now, required=True)
    solved_on = fields.Datetime()
    solved_by_id = fields.Many2one('res.users', ondelete='set null')

    @api.depends('check_id.name')
    def _compute_name(self):
        for finding in self:
            finding.name = finding.check_id.name

    @api.depends('severity')
    def _compute_severity_rank(self):
        rank = {'blocker': 0, 'warning': 1, 'info': 2}
        for finding in self:
            finding.severity_rank = rank.get(finding.severity, 3)

    @api.depends_context('uid')
    @api.depends('fix_id', 'state')
    def _compute_fix_allowed(self):
        for finding in self:
            finding.fix_allowed = bool(finding.state == 'open' and finding.fix_id and finding.fix_id._user_allowed())

    def action_apply_fix(self):
        self.ensure_one()
        if self.state != 'open':
            raise UserError(_("This finding is no longer open. Run Diagnose again to refresh it."))
        if not self.fix_id or not self.fix_id._user_allowed():
            raise UserError(_("You are not allowed to use this fix. An Inventory administrator can change this in Inventory Doctor settings."))
        return self.env['prisma.doctor.engine']._apply_fix(self)

    def action_ignore(self):
        self.write({'state': 'ignored', 'solved_on': fields.Datetime.now(), 'solved_by_id': self.env.uid})

    def action_reopen(self):
        self.write({'state': 'open', 'solved_on': False, 'solved_by_id': False})

    def action_open_picking(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'res_model': 'stock.picking',
            'res_id': self.picking_id.id,
            'view_mode': 'form',
        }

    def action_open_related(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Related transfers'),
            'res_model': 'stock.picking',
            'domain': [('id', 'in', self.related_picking_ids.ids)],
            'view_mode': 'list,form',
        }


class PrismaDoctorSuggestion(models.Model):
    """One place where free stock of the product sits, shown under a finding."""
    _name = 'prisma.doctor.suggestion'
    _description = 'Inventory Doctor stock location suggestion'
    _order = 'kind, free_qty desc'

    finding_id = fields.Many2one('prisma.doctor.finding', required=True, ondelete='cascade', index=True)
    location_id = fields.Many2one('stock.location', ondelete='cascade')
    location_name = fields.Char(help="Kept as text so users of other companies only see the name.")
    company_name = fields.Char()
    lot_id = fields.Many2one('stock.lot', ondelete='set null')
    free_qty = fields.Float(digits='Product Unit', string='Free quantity')
    kind = fields.Selection([
        ('source', 'Inside the source location'),
        ('warehouse', 'Same warehouse'),
        ('company', 'Other warehouse'),
        ('other_company', 'Other company'),
    ], required=True)
    can_take = fields.Boolean(compute='_compute_can_take')

    def _compute_can_take(self):
        for line in self:
            finding = line.finding_id
            line.can_take = bool(
                line.kind in ('warehouse', 'company') and line.location_id and finding.state == 'open'
                and finding.move_id and finding.move_id.state not in ('done', 'cancel')
            )

    def action_take_from_here(self):
        self.ensure_one()
        return self.env['prisma.doctor.engine']._open_take_from_location(self.finding_id, self.location_id)
