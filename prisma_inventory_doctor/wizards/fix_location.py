from odoo import _, api, fields, models
from odoo.exceptions import UserError


class PrismaDoctorFixLocation(models.TransientModel):
    _name = 'prisma.doctor.fix.location'
    _description = 'Take stock from another location'

    finding_id = fields.Many2one('prisma.doctor.finding', required=True, readonly=True)
    move_id = fields.Many2one(related='finding_id.move_id')
    product_id = fields.Many2one(related='finding_id.product_id')
    current_location_id = fields.Many2one(related='finding_id.move_id.location_id', string='Taken from now')
    location_id = fields.Many2one('stock.location', string='Take it from', required=True,
                                  domain="[('id', 'in', allowed_location_ids)]")
    allowed_location_ids = fields.Many2many('stock.location', compute='_compute_allowed_location_ids')

    @api.depends('finding_id')
    def _compute_allowed_location_ids(self):
        for wizard in self:
            wizard.allowed_location_ids = wizard.finding_id.suggestion_ids.filtered(
                lambda s: s.kind in ('warehouse', 'company') and s.location_id).location_id

    def action_confirm(self):
        self.ensure_one()
        if self.location_id not in self.allowed_location_ids:
            raise UserError(_("Choose one of the locations listed for this product."))
        fix = self.env['prisma.doctor.engine']._fix('take_from_location')
        return self.env['prisma.doctor.engine']._apply_fix(self.finding_id, fix=fix, location=self.location_id)
