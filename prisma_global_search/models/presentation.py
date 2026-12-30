"""How a record is presented: its app icon, document type, and status colour.

One place for all three, so a sales order looks the same in the result list, the
transaction flow, the recent records, and the contact card."""
import os

from odoo import fields
from odoo.modules.module import get_module_path
from odoo.tools import format_date, posix_to_ldml
from odoo.tools.misc import babel_locale_parse

from .compat import language, translator


def company_date_format(env):
    """The date format of the company's language, for dates typed in the search as
    well as shown in it. The user's own language if the company has none active."""
    code = env.company.sudo().partner_id.lang
    return (
        (code and language(env, code).date_format)
        or language(env, env.lang or "en_US").date_format or "%m/%d/%Y")


def company_date(env, value):
    """A date in the company's format, with any words in the user's language."""
    if not value:
        return ""
    locale = babel_locale_parse(language(env, env.lang or "en_US").code or "en_US")
    return format_date(env, value, date_format=posix_to_ldml(company_date_format(env), locale=locale))


ICON_PATH = "static/description/icon.png"

# Odoo's placeholder for modules without an icon. It says nothing about a record.
GENERIC_ICONS = {False, None, "", "/base/%s" % ICON_PATH, "/web/%s" % ICON_PATH}

# The app a user looks for a record in, when its technical module is not that app.
MODEL_APPS = {
    "res.partner": ("contacts",),
    "sale.order": ("sale_management", "sale"),
    "product.product": ("product",),
    "product.template": ("product",),
    "account.analytic.account": ("account", "project"),
    "account.analytic.line": ("hr_timesheet", "project", "account"),
    "res.users": (),
}
# Technical modules that ship without an icon, and the apps that use them.
MODULE_APPS = {
    "analytic": ("account", "project"),
    "sales_team": ("crm", "sale_management"),
    "resource": ("hr", "project"),
    "uom": ("product",),
    "payment": ("account",),
    "delivery": ("stock",),
    "stock_account": ("stock",),
    "sale_stock": ("sale_management",),
    "purchase_requisition": ("purchase",),
}


def is_generic_icon(path):
    return path in GENERIC_ICONS


def _module_icon(env, module):
    # registry._init_modules lists installed modules without reading a table that
    # ordinary users cannot access.
    if not module or module in ("base", "web") or module not in env.registry._init_modules:
        return False
    path = get_module_path(module, display_warning=False)
    if path and os.path.isfile(os.path.join(path, *ICON_PATH.split("/"))):
        return "/%s/%s" % (module, ICON_PATH)
    return False


def installed_app_icons(env):
    """Name and logo of every installed app, by name."""
    apps = env["ir.module.module"].sudo().search([("state", "=", "installed"), ("application", "=", True)])
    found = [{"name": app.shortdesc, "path": _module_icon(env, app.name)} for app in apps]
    return sorted((app for app in found if app["path"]), key=lambda app: app["name"].lower())


def guess_app_icon(env, model_name):
    """Icon of the installed app that a model belongs to, or False."""
    if model_name not in env:
        return False
    module = env[model_name]._original_module
    for name in (*MODEL_APPS.get(model_name, ()), module, *MODULE_APPS.get(module, ())):
        icon = _module_icon(env, name)
        if icon:
            return icon
    return False


def guess_menu_icon(env, model_name):
    """Icon of the first app whose menus open a model. Covers models made in Studio
    and modules without an icon. Reads every menu, so for synchronization only."""
    for menu in env["ir.ui.menu"].search([("action", "!=", False)], order="sequence, id"):
        action = menu.action
        if action._name != "ir.actions.act_window" or action.res_model != model_name:
            continue
        root = menu
        while root.parent_id:
            root = root.parent_id
        module, _separator, path = (root.web_icon or "").partition(",")
        if path and "," not in path:
            icon = "/%s/%s" % (module, path.lstrip("/"))
            if not is_generic_icon(icon):
                return icon
    return False


def app_icon(env, model_name, configured=None):
    """The configured icon when an administrator or the synchronization set one."""
    if configured is None and "global.search.provider.config" in env:
        configured = env["global.search.provider.config"].with_context(active_test=False).search(
            [("model_name", "=", model_name)], limit=1).module_icon
    return configured if not is_generic_icon(configured) else guess_app_icon(env, model_name)


def singular_name(env, model_name, default):
    """The name of one record, for providers whose name describes a whole list."""
    _ = translator(env)
    return {
        "sale.order": _("Sales Order"),
        "purchase.order": _("Purchase Order"),
        "account.move": _("Invoice"),
        "stock.picking": _("Transfer"),
        "mrp.production": _("Manufacturing Order"),
        "res.partner": _("Contact"),
        "product.product": _("Product"),
    }.get(model_name, default)


def new_document_name(env, model_name, context, default):
    """What a new, still empty record of the model is: a sales order starts as a
    quotation, and several documents share account.move."""
    _ = translator(env)
    if model_name == "account.move":
        return {
            "out_invoice": _("Customer Invoice"),
            "in_invoice": _("Vendor Bill"),
            "out_refund": _("Customer Credit Note"),
            "in_refund": _("Vendor Credit Note"),
        }.get(context.get("default_move_type"), _("Journal Entry"))
    return {
        "sale.order": _("Quotation"),
        "purchase.order": _("Request for Quotation"),
    }.get(model_name) or singular_name(env, model_name, default)


def document_type(record, default):
    """What a user would call this record: "Vendor Bill", not "Invoices, Bills,
    and Journal Entries"."""
    _ = translator(record.env)
    name = record._name
    if name == "account.move":
        return {
            "out_invoice": _("Customer Invoice"),
            "out_refund": _("Customer Credit Note"),
            "in_invoice": _("Vendor Bill"),
            "in_refund": _("Vendor Credit Note"),
            "out_receipt": _("Sales Receipt"),
            "in_receipt": _("Purchase Receipt"),
        }.get(record.move_type, _("Journal Entry"))
    if name == "sale.order" and record.state in ("draft", "sent"):
        return _("Quotation")
    if name == "purchase.order" and record.state in ("draft", "sent"):
        return _("Request for Quotation")
    if name == "stock.picking":
        return {
            "outgoing": _("Delivery"), "incoming": _("Receipt"),
        }.get(record.picking_type_id.code, _("Transfer"))
    return singular_name(record.env, name, default)


# Odoo's own list views colour these states the same way.
STATE_TONES = {
    "success": {"sale", "done", "posted", "paid", "purchase", "in_payment", "won", "approved", "validate"},
    "info": {"draft", "sent", "assigned", "confirmed", "progress", "new"},
    "warning": {"to approve", "waiting", "partial"},
    "danger": {"cancel", "cancelled", "canceled", "refused", "refuse", "overdue", "blocked", "lost"},
}


def state_tone(state):
    state = str(state or "").lower()
    return next((tone for tone, states in STATE_TONES.items() if state in states), "muted")


def selection_label(record, name):
    """Odoo's own label: "Fully Delivered", where the stored value is "full"."""
    value = record[name]
    field = getattr(record, "_fields", {}).get(name)
    if getattr(field, "type", None) == "selection":
        return dict(field._description_selection(record.env)).get(value, value) or ""
    return str(value).replace("_", " ").title()


def record_status(record):
    """(label, tone) of the record's own state, or an empty label without one."""
    field = record._fields.get("state")
    if not field or field.type != "selection" or not record.state:
        return "", "muted"
    labels = dict(field._description_selection(record.env))
    return status(record, record.state, labels.get(record.state, record.state))


def status(record, state, label):
    """(label, tone) for the status badge. A posted invoice says whether it is
    paid, which is what someone looking it up wants to know."""
    _ = translator(record.env)
    if record._name == "account.move" and state == "posted" and record.is_invoice(include_receipts=True):
        payment = record.payment_state
        due = record.invoice_date_due
        if (
            payment in ("not_paid", "partial") and due and due < fields.Date.context_today(record)
            and record.move_type not in ("out_refund", "in_refund")
        ):
            return _("Overdue"), "danger"
        labels = dict(record._fields["payment_state"]._description_selection(record.env))
        return labels.get(payment, label), "muted" if payment == "reversed" else state_tone(payment)
    return label, state_tone(state)
