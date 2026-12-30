"""The amount still open on invoices, payments, bank transactions and transfers.

Odoo's lists can only add up fields, and none of Odoo's own has these amounts. The
apps are optional, so the fields cannot be declared in Python: they are custom
fields, made as soon as the app is there."""
from odoo import api, fields, models

from .compat import filtered_access, has_access

OPEN_AMOUNT = "x_global_search_open_amount"
OPEN_CURRENCY = "x_global_search_currency_id"

# What each amount is computed from. Bank transactions and payments come before the journal entries
# they inherit from, or they would get the field of the entry.
DEPENDS = {
    "account.bank.statement.line": "move_id.line_ids.balance,is_reconciled",
    "account.payment": "amount_company_currency_signed,is_reconciled,move_id.line_ids.amount_residual",
    "account.move": "amount_residual_signed,move_type",
    "stock.picking": "move_ids.state,move_ids.product_uom_qty",
}
# Field on the move that leads to the order line with the agreed price, by kind of transfer.
ORDER_LINES = {
    "outgoing": ("sale_line_id", "sale.order.line"),
    "incoming": ("purchase_line_id", "purchase.order.line"),
}


class IrModelFields(models.Model):
    _inherit = "ir.model.fields"

    def _instanciate_attrs(self, field_data):
        attrs = super()._instanciate_attrs(field_data)
        if attrs and field_data["name"] in (OPEN_AMOUNT, OPEN_CURRENCY) and attrs.get("compute"):
            attrs["compute"] = api.depends_context("company", "uid")(attrs["compute"])
        return attrs


class GlobalSearchOpenAmount(models.AbstractModel):
    _name = "global.search.open.amount"
    _description = "Global Search Open Amount"

    @api.model
    def _forget_removed(self):
        """Uninstalling an app takes its fields and lists along, but not always their
        external ids, which then block uninstalling this module or adding the app again."""
        self.env.cr.execute("""
            DELETE FROM ir_model_data data
             WHERE data.module = 'prisma_global_search'
               AND (data.model = 'ir.model.fields' AND data.name LIKE 'field\\_%%\\_\\_x\\_global\\_search\\_%%'
                    AND NOT EXISTS (SELECT 1 FROM ir_model_fields field WHERE field.id = data.res_id)
                    OR data.model = 'ir.ui.view' AND data.name LIKE 'tile\\_list\\_%%'
                    AND NOT EXISTS (SELECT 1 FROM ir_ui_view view WHERE view.id = data.res_id))
        """)
        if self.env.cr.rowcount:
            self.env.transaction.invalidate_ormcache()

    @api.model
    def _sync_fields(self):
        """Add the fields to the apps that are installed. Costs two queries otherwise."""
        self._forget_removed()
        Fields = self.env["ir.model.fields"].sudo().with_context(lang=None)
        wanted = [name for name in DEPENDS if name in self.env]
        existing = {
            (field.model, field.name) for field in
            Fields.search([("model", "in", wanted), ("name", "in", (OPEN_AMOUNT, OPEN_CURRENCY))])
        }
        for model_name in wanted:
            for name, values in (
                (OPEN_CURRENCY, {
                    "field_description": "Current Currency", "ttype": "many2one", "relation": "res.currency",
                    "depends": False}),
                (OPEN_AMOUNT, {
                    "field_description": "Open Amount", "ttype": "monetary", "currency_field": OPEN_CURRENCY,
                    "depends": DEPENDS[model_name]}),
            ):
                if (model_name, name) in existing:
                    continue
                field = Fields.create({
                    **values, "name": name, "model_id": self.env["ir.model"]._get_id(model_name),
                    "state": "manual", "store": False, "readonly": True, "copied": False,
                    "compute": "self.env['global.search.open.amount']._fill(self, '%s')" % name,
                })
                # Owned by this module, so that uninstalling it removes them.
                self.env["ir.model.data"].sudo().create({
                    "module": "prisma_global_search", "model": "ir.model.fields", "res_id": field.id,
                    "name": "field_%s__%s" % (model_name.replace(".", "_"), name), "noupdate": True,
                })

    @api.model
    def _fill(self, records, name):
        if name == OPEN_CURRENCY:
            records[OPEN_CURRENCY] = self.env.company.currency_id
            return
        amounts = records.env[self._name]._amounts(records)
        for record in records:
            record[OPEN_AMOUNT] = amounts.get(record.id) or 0.0

    @api.model
    def _amounts(self, records):
        """Open amount by record, in the currency of the current company; None where
        this user may not see the prices."""
        return {
            "account.move": self._of_moves,
            "account.payment": self._of_payments,
            "account.bank.statement.line": self._of_bank_transactions,
            "stock.picking": self._of_transfers,
        }[records._name](records)

    def _convert(self, amount, company):
        current = self.env.company
        return (company or current).sudo().currency_id._convert(
            amount, current.currency_id, current, fields.Date.context_today(self))

    def _of_moves(self, moves):
        """What is still owed, positive for invoices and bills, negative for credit notes."""
        return {
            move.id: self._convert(
                -move.amount_residual_signed if move.is_purchase_document(include_receipts=True)
                else move.amount_residual_signed, move.company_id)
            for move in moves
        }

    def _of_payments(self, payments):
        """The part no invoice or bill explains yet, or the whole payment while it is
        not confirmed. Money in and out both count as work, so neither is negative."""
        amounts = {}
        for payment in payments:
            amount = abs(payment.amount_company_currency_signed)
            if payment.move_id and payment.state != "draft" and not payment.is_reconciled:
                counterpart = payment.sudo()._seek_for_lines()[1]
                amount = abs(sum(counterpart.mapped("amount_residual"))) if counterpart else amount
            amounts[payment.id] = self._convert(amount, payment.company_id)
        return amounts

    def _of_bank_transactions(self, lines):
        """The part of the transaction that is not matched, money in and out alike."""
        return {
            line.id: self._convert(
                abs(sum(line.sudo()._seek_for_lines()[1].mapped("balance"))), line.company_id)
            for line in lines
        }

    def _of_transfers(self, transfers):
        """Untaxed value of the goods still to be delivered or received."""
        amounts = {}
        # Loaded together; reading the transfer is what the user needs rights for.
        pickings = transfers.sudo()
        moves = pickings.move_ids.filtered(lambda move: move.state not in ("done", "cancel"))
        readable = {}
        for name, line_model in ORDER_LINES.values():
            if name not in moves._fields or line_model not in self.env:
                continue
            allowed = has_access(self.env[line_model], "read")
            lines = moves[name]
            readable[name] = set(
                filtered_access(lines.with_user(self.env.user), "read").ids) if allowed else None
        for picking in pickings:
            name = ORDER_LINES.get(picking.picking_type_code, (None,))[0]
            if name is None:
                amounts[picking.id] = 0.0
                continue
            allowed = readable.get(name, set())
            open_moves = picking.move_ids & moves
            if allowed is None or (name in readable and open_moves[name].filtered(lambda line: line.id not in allowed)):
                amounts[picking.id] = None
                continue
            amounts[picking.id] = self.env.company.currency_id.round(
                self._goods_value(
                    open_moves, name if name in readable else None, picking.picking_type_code))
        return amounts

    def _goods_value(self, moves, line_field, code):
        company, today = self.env.company, fields.Date.context_today(self)
        total, kits = 0.0, set()
        for move in moves:
            line = move[line_field] if line_field else None
            if line and line.product_id == move.product_id:
                ordered = line.product_uom_qty if code == "outgoing" else line.product_qty
                line_uom = line.product_uom_id if "product_uom_id" in line._fields else line.uom_id
                quantity = move.uom_id._compute_quantity(move.product_uom_qty, line_uom, round=False)
                amount, currency = (line.price_subtotal / ordered * quantity if ordered else 0.0), line.currency_id
            elif line:
                # A kit: its parts have no price of their own, the kit counts once.
                if line.id in kits:
                    continue
                kits.add(line.id)
                ordered = line.product_uom_qty if code == "outgoing" else line.product_qty
                done = line.qty_delivered if code == "outgoing" else line.qty_received
                amount = line.price_subtotal * max(0.0, ordered - done) / ordered if ordered else 0.0
                currency = line.currency_id
            else:
                product = move.product_id.with_company(move.company_id)
                price = product.lst_price if code == "outgoing" else product.standard_price
                currency = (product.currency_id if code == "outgoing" else product.cost_currency_id)
                amount = price * move.product_qty
            total += currency._convert(amount, company.currency_id, company, today, round=False)
        return total
