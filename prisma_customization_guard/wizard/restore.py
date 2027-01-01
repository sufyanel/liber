from odoo import fields, models


class PcgRestore(models.TransientModel):
    _name = "pcg.restore"
    _description = "Undo a Customization Change"

    change_id = fields.Many2one("pcg.change", required=True, ondelete="cascade")
    summary = fields.Char(related="change_id.summary")
    values_html = fields.Html(related="change_id.values_html", sanitize=False)
    diff_html = fields.Html(related="change_id.diff_html", sanitize=False)
    has_text = fields.Boolean(related="change_id.has_text")
    later_count = fields.Integer(compute="_compute_later", string="Later Changes")

    def _compute_later(self):
        for rec in self:
            change = rec.change_id
            rec.later_count = self.env["pcg.change"].search_count([
                ("res_model", "=", change.res_model), ("res_id", "=", change.res_id),
                ("id", "!=", change.id), ("date", ">=", change.date), ("id", ">", change.id)])

    def action_confirm(self):
        self.ensure_one()
        record = self.change_id._restore()
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "type": "success",
                "message": self.env._("%s is back to how it was before this change.", record.display_name),
                "next": {"type": "ir.actions.act_window_close"},
            },
        }
