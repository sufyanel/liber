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
    message = fields.Text(required=True, string='Summary')
    facts = fields.Text('What we see', help="The numbers and records the finding is based on.")
    cause = fields.Text('Why', help="The Odoo rule or setting that leads to this.")
    impact = fields.Text('If you validate now', help="What Odoo does if you press Validate as things are.")
    action_text = fields.Text('What to do')
    verdict = fields.Selection([
        ('free_now', 'Free now, not reserved yet'),
        ('held_by_later', 'Held by a transfer behind this one'),
        ('held_by_earlier', 'Held by transfers ahead of this one'),
        ('elsewhere', 'Free in another location'),
        ('incoming', 'On the way'),
        ('incoming_late', 'On the way, but late'),
        ('short', 'Not enough anywhere'),
    ], help="The conclusion of the availability check.")
    ledger_ids = fields.One2many('prisma.doctor.ledger', 'finding_id', string='Availability')
    state = fields.Selection([
        ('open', 'Open'),
        ('solved', 'Solved'),
        ('ignored', 'Ignored'),
    ], default='open', required=True, index=True)
    picking_id = fields.Many2one('stock.picking', string='Transfer', ondelete='cascade', index=True)
    picking_type_id = fields.Many2one(related='picking_id.picking_type_id', store=True)
    move_id = fields.Many2one('stock.move', ondelete='set null')
    move_line_id = fields.Many2one('stock.move.line', ondelete='set null')
    product_id = fields.Many2one('product.product', ondelete='cascade', index=True)
    location_id = fields.Many2one('stock.location', ondelete='cascade')
    lot_id = fields.Many2one('stock.lot', ondelete='cascade')
    quant_id = fields.Many2one('stock.quant', ondelete='set null')
    case_id = fields.Many2one('prisma.doctor.case', 'Diagnosis', readonly=True, ondelete='set null', index=True)
    area = fields.Selection(related='check_id.area', store=True, string='Area')
    res_model = fields.Char('Record model', readonly=True, index=True)
    res_id = fields.Integer('Record ID', readonly=True)
    record_name = fields.Char('Record', readonly=True,
                              help="The order, rule, operation type or other record the finding is about.")
    related_picking_ids = fields.Many2many('stock.picking', 'prisma_doctor_finding_picking_rel',
                                           'finding_id', 'picking_id', string='Related transfers')
    suggestion_ids = fields.One2many('prisma.doctor.suggestion', 'finding_id', string='Where the stock is')
    quantity = fields.Float(digits='Product Unit', readonly=True,
                            help="The quantity concerned: missing, wrong, or sitting in stock.")
    value = fields.Float('Value at stake', digits='Product Price', readonly=True,
                         help="The quantity concerned at the product cost, or the amount that differs.")
    cure_value = fields.Float(readonly=True, help="Technical: the figure the cure sets, for example a new minimum.")
    fix_id = fields.Many2one('prisma.doctor.fix', 'Cure', ondelete='set null')
    fix_allowed = fields.Boolean(compute='_compute_fix_allowed')
    fix_needs_confirmation = fields.Boolean(related='fix_id.needs_confirmation')
    company_id = fields.Many2one('res.company', required=True, default=lambda self: self.env.company, index=True)
    found_on = fields.Datetime(default=fields.Datetime.now, required=True)
    solved_on = fields.Datetime('Solved on')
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

    def action_open_record(self):
        self.ensure_one()
        if not self.res_model or not self.res_id or self.res_model not in self.env:
            return False
        record = self.env[self.res_model].browse(self.res_id).exists()
        if not record:
            raise UserError(_("This record no longer exists. Run the scan again to refresh the findings."))
        return {'type': 'ir.actions.act_window', 'res_model': self.res_model, 'res_id': record.id,
                'view_mode': 'form', 'views': [(False, 'form')], 'target': 'current'}

    def action_apply_fix(self):
        self.ensure_one()
        if self.state != 'open':
            raise UserError(_("This finding is no longer open. Run Diagnose again to refresh it."))
        if not self.fix_id or not self.fix_id._user_allowed():
            raise UserError(_("You are not allowed to use this cure. An Inventory administrator can change this in "
                              "Inventory Doctor settings, Cures."))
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


class PrismaDoctorLedger(models.Model):
    """One line of the availability picture of a product: stock, who holds it, what arrives."""
    _name = 'prisma.doctor.ledger'
    _description = 'Inventory Doctor availability line'
    _order = 'sequence, id'

    finding_id = fields.Many2one('prisma.doctor.finding', required=True, ondelete='cascade', index=True)
    sequence = fields.Integer()
    kind = fields.Selection([
        ('on_hand', 'On hand'),
        ('this', 'Needed here'),
        ('ahead', 'Held, ahead of this one'),
        ('behind', 'Held, behind this one'),
        ('free', 'Free'),
        ('incoming', 'Arriving'),
        ('elsewhere', 'Free elsewhere'),
    ], required=True)
    label = fields.Char('Where or what')
    picking_id = fields.Many2one('stock.picking', 'Transfer', ondelete='set null')
    reference = fields.Char()
    date = fields.Datetime()
    priority = fields.Boolean('Urgent')
    quantity = fields.Float(digits='Product Unit')
    note = fields.Char()

    def action_open(self):
        self.ensure_one()
        if not self.picking_id:
            return False
        return {'type': 'ir.actions.act_window', 'res_model': 'stock.picking', 'res_id': self.picking_id.id,
                'view_mode': 'form'}
