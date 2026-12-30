"""What a scanned or typed product, lot or package is, where it is and where it went."""
from odoo import _, api, fields, models
from odoo.tools import float_repr

from . import presentation
from .compat import has_access

CARD_MODELS = {"product.product", "stock.lot", "stock.package"}
MAX_LOCATIONS = 3
MAX_LINES = 4
MAX_RELATED = 3


class GlobalSearchStockCard(models.AbstractModel):
    _name = "global.search.stock.card"
    _description = "Global Search Stock Card"

    @api.model
    def _quantity(self, amount, uom):
        digits = self.env["decimal.precision"].precision_get("Product Unit of Measure")
        text = float_repr(amount, digits)
        text = text.rstrip("0").rstrip(".") if "." in text else text
        return "%s %s" % (text if text not in ("-0", "") else "0", uom.name or "")

    @api.model
    def _details(self, record):
        """Facts, contents and related documents, all under the user's own rights."""
        manager = self.env["global.search.manager"]
        facts, lines, quantity, product = [], [], "", self.env["product.product"]
        if record._name == "product.product":
            product = record
        elif record._name == "stock.lot":
            product = record.product_id

        if "stock.quant" in self.env and manager._model_has_access("stock.quant", "read"):
            by_product, by_location, lots = {}, {}, set()
            for item, location, lot, amount in self.env["stock.quant"]._read_group(
                    self._quant_domain(record), ["product_id", "location_id", "lot_id"], ["quantity:sum"]):
                by_product[item] = by_product.get(item, 0.0) + amount
                by_location[location] = by_location.get(location, 0.0) + amount
                if lot and amount > 0:
                    lots.add(lot.id)
            by_location = {place: amount for place, amount in by_location.items() if amount}
            if record._name == "stock.package":
                product = next(iter(by_product)) if len(by_product) == 1 else product
                if len(by_product) > 1:
                    facts.append({"label": _("Products"), "value": str(len(by_product))})
                    lines = [{"name": item.display_name, "product_name": item.display_name,
                              "qty": self._quantity(amount, item.uom_id), "price_unit": "", "price_subtotal": "",
                              "subtotal": ""} for item, amount in by_product.items()]
            if product:
                quantity = self._quantity(by_product.get(product, 0.0), product.uom_id)
                facts.append({"label": _("On Hand"), "value": quantity})
            places = sorted(by_location.items(), key=lambda item: -item[1])
            names = [
                "%s (%s)" % (place.display_name, self._quantity(amount, product.uom_id))
                if product and len(places) > 1 else place.display_name
                for place, amount in places[:MAX_LOCATIONS]]
            if len(places) > MAX_LOCATIONS:
                names.append(_("%s more", len(places) - MAX_LOCATIONS))
            facts.append({"label": _("Location"), "value": ", ".join(names) or _("Not in stock")})
            expiry = self._expiry(record, lots)
            if expiry:
                facts.append(expiry)
        if product and record._name != "product.product":
            facts.insert(0, {"label": _("Product"), "value": product.display_name})
        return {"facts": facts, "lines": lines[:MAX_LINES], "line_count": len(lines),
                "related_documents": self._related(record)}

    @api.model
    def _quant_domain(self, record):
        companies = self.env.context.get("allowed_company_ids") or self.env.company.ids
        owner = {
            "product.product": ("product_id", "=", record.id),
            "stock.lot": ("lot_id", "=", record.id),
            "stock.package": ("package_id", "=", record.id),
        }[record._name]
        return [owner, ("location_id.usage", "=", "internal"), ("company_id", "in", companies)]

    @api.model
    def _expiry(self, record, lot_ids):
        Lot = self.env.get("stock.lot")
        if Lot is None or "expiration_date" not in Lot._fields or not has_access(Lot, "read"):
            return None
        lots = record if record._name == "stock.lot" else Lot.search([("id", "in", list(lot_ids))])
        dates = [lot.expiration_date for lot in lots if lot.expiration_date]
        if not dates:
            return None
        day = fields.Datetime.context_timestamp(self, min(dates)).date()
        label = _("Expiry Date") if len(set(dates)) == 1 else _("First Expiry Date")
        return {"label": label, "value": presentation.company_date(self.env, day),
                "is_late": day < fields.Date.context_today(self)}

    @api.model
    def _related(self, record):
        """The latest receipts, deliveries and manufacturing orders."""
        manager = self.env["global.search.manager"]
        searches = []
        if "stock.picking" in self.env:
            moved = {
                "product.product": [("move_ids.product_id", "=", record.id)],
                "stock.lot": [("move_ids.move_line_ids.lot_id", "=", record.id)],
                "stock.package": ["|", ("move_ids.move_line_ids.package_id", "=", record.id),
                                  ("move_ids.move_line_ids.result_package_id", "=", record.id)],
            }[record._name]
            searches += [
                (_("Receipt"), "stock.picking", moved + [("picking_type_code", "=", "incoming")], "scheduled_date desc"),
                (_("Delivery"), "stock.picking", moved + [("picking_type_code", "=", "outgoing")], "scheduled_date desc"),
            ]
        if "mrp.production" in self.env:
            made = {
                "product.product": ["|", ("product_id", "=", record.id), ("move_raw_ids.product_id", "=", record.id)],
                "stock.lot": ["|", ("move_finished_ids.move_line_ids.lot_id", "=", record.id),
                              ("move_raw_ids.move_line_ids.lot_id", "=", record.id)],
                "stock.package": ["|", ("move_finished_ids.move_line_ids.result_package_id", "=", record.id),
                                  ("move_raw_ids.move_line_ids.package_id", "=", record.id)],
            }[record._name]
            searches.append((_("Manufacturing Order"), "mrp.production", made, "date_start desc"))
        companies = self.env.context.get("allowed_company_ids") or self.env.company.ids
        documents = []
        for label, model_name, domain, order in searches:
            if not manager._model_has_access(model_name, "read"):
                continue
            for document in self.env[model_name].search(
                    domain + [("company_id", "in", companies), ("state", "!=", "cancel")],
                    order="%s, id desc" % order, limit=MAX_RELATED):
                status, tone = presentation.record_status(document)
                documents.append({
                    "label": label, "reference": document.display_name, "model": model_name, "id": document.id,
                    "res_id": document.id,
                    "status_label": status, "status_tone": tone,
                    "action": {"type": "ir.actions.act_window", "res_model": model_name, "res_id": document.id,
                               "views": [[False, "form"]], "target": "current"},
                })
        return documents
