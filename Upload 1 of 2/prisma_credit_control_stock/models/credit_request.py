from odoo import api, fields, models


class PrismaCreditRequest(models.Model):
    _inherit = "prisma.credit.request"

    picking_id = fields.Many2one("stock.picking", string="Delivery", readonly=True, index=True)

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get("res_model") == "stock.picking":
                vals["picking_id"] = vals.get("res_id")
        return super().create(vals_list)

    def _continue_document(self, doc):
        if doc._name == "stock.picking":
            # Validation may need a person (quantities, backorders), so only say it is free.
            doc.message_post(body=self.env._("Credit released. The delivery can be validated."))
            return
        return super()._continue_document(doc)
