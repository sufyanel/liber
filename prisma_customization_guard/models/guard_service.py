"""The checks and the change log shared by every watched object."""
import datetime
import json
import logging
import time

import pytz

import odoo.modules.module
from markupsafe import Markup

from odoo import api, fields, models, SUPERUSER_ID
from odoo.exceptions import AccessError, RedirectWarning
from odoo.http import request

from .guard_object import RISK_ORDER

_logger = logging.getLogger(__name__)

PARAM = "prisma_customization_guard.%s"
SESSION_KEY = "pcg_unlocked_until"
SESSION_REASON = "pcg_unlock_reason"
API_PATHS = ("/xmlrpc", "/jsonrpc", "/json/2", "/doc/")
STUDIO_PATHS = ("/web_studio",)
LOGIN_PATHS = ("/web/login", "/web/session/authenticate", "/odoo/login")
KIND_LABELS = {
    "ir.ui.view": "View",
    "ir.model": "Model",
    "ir.model.fields": "Field",
    "ir.model.fields.selection": "Selection value",
    "ir.ui.menu": "Menu",
    "ir.actions.act_window": "Window action",
    "ir.actions.server": "Server action",
    "ir.actions.report": "Report",
    "base.automation": "Automation rule",
    "ir.cron": "Scheduled action",
    "ir.access": "Access rule",
    "res.groups": "Group",
    "res.users": "User access rights",
    "ir.config_parameter": "System parameter",
    "mail.template": "Email template",
    "ir.default": "Default value",
}
WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
MAX_TEXT = 200000


class PcgGuard(models.AbstractModel):
    _name = "pcg.guard"
    _description = "Customization Guard Service"

    # ------------------------------------------------------------------ settings

    @api.model
    def _setting(self, name, kind="str", default=None):
        params = self.env["ir.config_parameter"].sudo()
        key = PARAM % name
        if kind == "bool":
            return params.get_bool(key, default if default is not None else False)
        if kind == "int":
            return params.get_int(key, default if default is not None else 0)
        return params.get_str(key, default if default is not None else "")

    # ------------------------------------------------------------------ Studio bridge

    @api.model
    def _install_studio_bridge(self):
        """Studio support lives in a small module that installs by itself with Studio. A database that
        updates from an earlier version gets it here, during the update."""
        Module = self.env["ir.module.module"].sudo()
        if not Module.search_count([("name", "=", "web_studio"), ("state", "in", ("installed", "to upgrade"))]):
            return
        bridge = Module.search([("name", "=", "prisma_customization_guard_studio")])
        if not bridge:
            Module.update_list()
            bridge = Module.search([("name", "=", "prisma_customization_guard_studio")])
        if bridge and bridge.state == "uninstalled":
            bridge.button_install()

    # ------------------------------------------------------------------ context

    @api.model
    def _is_system_work(self, records):
        """Module installs, upgrades, uninstalls and registry loading are never logged or blocked."""
        env = records.env
        ctx = env.context
        if not env.registry.ready or env.registry.uninstalling_modules:
            return True
        if ctx.get("install_mode") or ctx.get("install_module") or ctx.get("force_delete"):
            return True
        if ctx.get("pcg_skip"):
            return True
        return False

    @api.model
    def _request_path(self):
        try:
            return request.httprequest.path if request else ""
        except RuntimeError:
            return ""

    @api.model
    def _source(self, env):
        path = self._request_path()
        if env.context.get("studio") or path.startswith(STUDIO_PATHS):
            return "studio"
        if env.context.get("pcg_settings"):
            return "settings"
        if not path:
            return "system"
        if path.startswith(API_PATHS):
            return "api"
        if env.context.get("import_file"):
            return "import"
        try:
            debug = request.session.debug if request else ""
        except (RuntimeError, AttributeError):
            debug = ""
        return "developer" if debug else "screen"

    @api.model
    def _client_info(self):
        info = {}
        if not request:
            return info
        try:
            if self._setting("log_ip", "bool", True):
                info["ip_address"] = request.httprequest.remote_addr or False
            if self._setting("log_browser", "bool", True):
                agent = request.httprequest.user_agent
                browser = " ".join(filter(None, [(agent.browser or "").title(), agent.version or ""]))
                platform = (agent.platform or "").title()
                info["browser"] = ", ".join(filter(None, [browser, platform])) or False
            if self._setting("log_country", "bool", True):
                # Odoo's own GeoIP lookup reads a local database file. Nothing is sent outside.
                geoip = request.geoip
                info["country"] = (geoip.country_name if geoip else "") or False
        except Exception:  # noqa: BLE001 - the change itself must never fail because of client details
            _logger.debug("Customization Guard could not read client details", exc_info=True)
        return info

    @api.model
    def _session_unlocked_until(self):
        try:
            return float(request.session.get(SESSION_KEY) or 0) if request else 0.0
        except (RuntimeError, AttributeError):
            return 0.0

    @api.model
    def _is_unlocked(self):
        return self._session_unlocked_until() > time.time()

    @api.model
    def _session_reason(self):
        try:
            return (request.session.get(SESSION_REASON) or "") if request else ""
        except (RuntimeError, AttributeError):
            return ""

    @api.model
    def _keep_unlocked_in_studio(self, studio):
        """Each save in Studio moves the end of the unlock forward, so an Editor is never stopped mid work."""
        if not studio or not request or not self._setting("studio_keep", "bool", True):
            return
        if not self._is_unlocked():
            return
        minutes = self._setting("unlock_minutes", "int", 30) or 30
        try:
            request.session[SESSION_KEY] = max(self._session_unlocked_until(), time.time() + minutes * 60)
        except (RuntimeError, AttributeError):
            pass

    # ------------------------------------------------------------------ lock

    @api.model
    def _in_change_window(self, user):
        if not self._setting("window_enabled", "bool"):
            return True
        tz = pytz.timezone(user.tz or self.env.company.partner_id.tz or "UTC")
        now = datetime.datetime.now(tz)
        raw = self._setting("window_days") or "mon,tue,wed,thu,fri"
        days = [] if raw == "none" else raw.split(",")
        if WEEKDAYS[now.weekday()] not in days:
            return False
        start = float(self._setting("window_start") or 0)
        end = float(self._setting("window_end") or 24)
        hour = now.hour + now.minute / 60.0
        return start <= hour < end

    @api.model
    def _check_lock(self, records, rule, operation, studio):
        """Raise when the current user may not change this object now."""
        if not rule["lock"] or not self._setting("lock_enabled", "bool"):
            return
        env = records.env
        if env.context.get("pcg_settings") and not studio:
            # Saving Settings switches views and groups on and off as the user. That is configuration.
            return
        if env.su and not studio:
            return
        user = env.user
        if user.id == SUPERUSER_ID:
            return
        reason = False
        path = self._request_path()
        is_api = path.startswith(API_PATHS)
        if not user.has_group("prisma_customization_guard.group_editor"):
            reason = "not_editor"
        elif not self._in_change_window(user):
            reason = "window"
        elif is_api:
            if not self._setting("allow_api", "bool"):
                reason = "api"
        elif not request:
            # Scheduled actions and shell scripts run as a user but without a browser session.
            if not self._setting("allow_background", "bool", True):
                reason = "locked"
        elif self._setting("unlock_mode", default="password") != "none" and not self._is_unlocked():
            reason = "locked"
        if reason:
            self._block(records, reason)
        self._keep_unlocked_in_studio(studio or path.startswith(STUDIO_PATHS))

    @api.model
    def _block(self, records, reason):
        _ = self.env._
        kind = KIND_LABELS.get(records._name, records._name)
        messages = {
            "not_editor": _("Customizing is locked. Only Customization Editors may change %s records. "
                            "Ask an administrator to add you to the Editors.", kind),
            "window": _("Customizing is only allowed during the change hours set in Settings."),
            "api": _("Changing %s records through the API is not allowed. "
                     "An administrator can allow it in Settings, Customization Guard.", kind),
            "locked": _("Customizing is locked. Unlock it with your password to change %s records.", kind),
            "lockout": _("Unlocking is paused after too many wrong attempts. Try again later."),
        }
        message = messages[reason]
        self._record_event_outside(
            "blocked", reason=reason, res_model=records._name,
            summary=_("%(user)s tried to change a %(kind)s: %(why)s", user=self.env.user.name, kind=kind.lower(),
                      why=dict(self.env["pcg.event"]._fields["reason"].selection)[reason]))
        if reason == "locked" and request:
            action = self.env.ref("prisma_customization_guard.action_pcg_unlock", raise_if_not_found=False)
            if action:
                in_studio = bool(records.env.context.get("studio")) or self._request_path().startswith(STUDIO_PATHS)
                # Studio keeps a refused save as an error in its editor, so it is reloaded after unlocking.
                raise RedirectWarning(message, action.id, _("Unlock"),
                                      {"pcg_reload": True} if in_studio else None)
        raise AccessError(message)

    # ------------------------------------------------------------------ events

    @api.model
    def _record_event_outside(self, event_type, **vals):
        """Write an event in its own transaction, so it is kept even when the change is refused."""
        vals.update(self._client_info())
        vals.update({"event_type": event_type, "user_id": self.env.uid})
        alert = event_type in ("blocked", "lockout") and self._setting("alert_blocked", "bool", True)
        if odoo.modules.module.current_test:
            # Test cases cannot open a second connection that sees their own uncommitted users.
            event = self.env["pcg.event"].sudo().create(vals)
            if alert:
                self._send_alert(event=event)
            return
        try:
            with self.env.registry.cursor() as cr:
                env = api.Environment(cr, SUPERUSER_ID, {"lang": self.env.lang})
                event = env["pcg.event"].create(vals)
                if alert:
                    env["pcg.guard"]._send_alert(event=event)
        except Exception:  # noqa: BLE001
            _logger.warning("Customization Guard could not record an event", exc_info=True)

    @api.model
    def _record_event(self, event_type, **vals):
        vals.update(self._client_info())
        vals.update({"event_type": event_type, "user_id": self.env.uid})
        return self.env["pcg.event"].sudo().create(vals)

    # ------------------------------------------------------------------ change log

    @api.model
    def _display(self, record, name, value):
        field = record._fields[name]
        if value in (False, None, "") and field.type != "boolean":
            return ""
        if field.type == "boolean":
            return self.env._("Yes") if value else self.env._("No")
        if field.type == "many2one":
            rec = self.env[field.comodel_name].sudo().browse(value).exists()
            return rec.display_name if rec else str(value)
        if field.type == "many2many":
            recs = self.env[field.comodel_name].sudo().browse(value or []).exists()
            return ", ".join(recs.mapped("display_name"))
        if field.type == "selection":
            try:
                selection = field._description_selection(self.env)
            except Exception:  # noqa: BLE001
                selection = []
            return dict(selection).get(value, value)
        text = str(value)
        return text if len(text) <= 300 else text[:300] + "..."

    @api.model
    def _raw(self, record, name):
        field = record._fields[name]
        value = record[name]
        if field.type == "many2one":
            return value.id or False
        if field.type in ("many2many", "one2many"):
            return value.ids
        if field.type in ("date", "datetime"):
            return fields.Datetime.to_string(value) if value else False
        if field.type in ("monetary", "float", "integer", "boolean", "char", "text", "selection", "html"):
            return value if value is not None else False
        return str(value) if value else False

    @api.model
    def _snapshot(self, records, names):
        data = {}
        for rec in records.sudo().with_context(active_test=False, prefetch_fields=False):
            data[rec.id] = {name: self._raw(rec, name) for name in names if name in rec._fields}
        return data

    @api.model
    def _target(self, record):
        """The business object a customization applies to, for grouping in the reports."""
        model = False
        for name in ("model", "res_model", "model_name"):
            if name in record._fields and isinstance(record[name], str) and record[name]:
                model = record[name]
                break
        if not model:
            for name in ("model_id", "binding_model_id"):
                if name in record._fields and record[name]:
                    model = record[name].model
                    break
        if record._name == "ir.model":
            model = record.model
        elif record._name == "ir.model.fields.selection":
            model = record.field_id.model
        elif record._name == "ir.ui.menu" and record.action and getattr(record.action, "res_model", False):
            model = record.action.res_model
        name = False
        if model and model in self.env:
            name = self.env["ir.model"]._get(model).name if self.env["ir.model"]._get(model) else model
        return model or False, name or model or False

    @api.model
    def _record_label(self, record):
        record = record.sudo()
        try:
            if record._name == "ir.model.fields":
                label = "%s (%s)" % (record.field_description, record.name)
            elif record._name == "ir.model.fields.selection":
                label = "%s (%s)" % (record.name, record.field_id.field_description)
            elif record._name == "ir.ui.menu":
                label = record.complete_name
            else:
                label = record.display_name
        except Exception:  # noqa: BLE001
            label = False
        return label or "%s %s" % (record._name, record.id)

    @api.model
    def _risk_for(self, record, rule, field_info):
        risk = rule["risk"]
        if record._name == "ir.actions.server" and record.sudo().state == "code":
            risk = "high"
        if record._name == "base.automation" and any(a.state == "code" for a in record.sudo().action_server_ids):
            risk = "high"
        if record._name == "res.users" and "group_ids" in field_info:
            risk = "high"
        return risk

    @api.model
    def _log(self, records, operation, rule, before=None, after=None, labels=None, studio=False):
        """Write one change line per record. ``before`` and ``after`` map record ids to raw values."""
        before = before or {}
        after = after or {}
        labels = labels or {}
        env = records.env
        source = "studio" if studio else self._source(env)
        if source == "system" and not self._setting("log_background", "bool", True):
            return self.env["pcg.change"]
        if source == "settings" and not self._setting("log_settings", "bool", True):
            return self.env["pcg.change"]
        client = self._client_info()
        unlocked = self._is_unlocked()
        reason_text = (self._session_reason() or False) if unlocked else False
        restore_of = env.context.get("pcg_restore_of")
        review_from = self._setting("review_from", default="high")
        text_field = rule["text_field"]
        kind = KIND_LABELS.get(records._name, records._name)
        vals_list = []
        for rec_id in (list(before) or list(after)) if operation != "create" else list(after):
            old = before.get(rec_id, {})
            new = after.get(rec_id, {})
            record = records.browse(rec_id)
            info = {}
            names = set(old) | set(new)
            for name in names:
                if name not in records._fields:
                    continue
                o, n = old.get(name, False), new.get(name, False)
                if operation == "update" and o == n:
                    continue
                if operation == "create" and n in (False, None, "", []):
                    continue
                field = records._fields[name]
                if name == text_field:
                    o_disp = n_disp = self.env._("See the difference below")
                else:
                    o_disp = self._display(record, name, o) if operation != "create" else ""
                    n_disp = self._display(record, name, n) if operation != "delete" else ""
                info[name] = {
                    "label": field._description_string(self.env) if hasattr(field, "_description_string")
                    else field.string,
                    "old": o, "new": n, "old_display": o_disp, "new_display": n_disp,
                }
            if operation == "update" and not info:
                continue
            if operation == "delete":
                label = labels.get(rec_id) or "%s %s" % (records._name, rec_id)
                target_model, target_name = labels.get(("target", rec_id), (False, False))
            else:
                label = self._record_label(record)
                target_model, target_name = self._target(record.sudo())
            old_text = new_text = False
            if text_field:
                old_text = old.get(text_field) or False
                new_text = new.get(text_field) or False
                if operation == "update" and old_text == new_text:
                    old_text = new_text = False
            risk = self._risk_for(record if operation != "delete" else records.browse(), rule, info)
            needs_review = (source != "settings" and review_from != "none"
                            and RISK_ORDER[risk] >= RISK_ORDER.get(review_from, 3))
            op = "restore" if restore_of and operation == "update" else operation
            if op == "update" and self._merge_into_same_save(records, rec_id, info, old_text, new_text):
                continue
            summary = self.env["pcg.change"]._describe(
                op, label, kind, target_name, info, old_text, new_text, records._name)
            vals_list.append({
                "user_id": env.uid,
                "object_id": rule["id"],
                "res_model": records._name,
                "res_id": rec_id,
                "record_name": label,
                "target_model": target_model,
                "target_name": target_name,
                "operation": op,
                "source": source,
                "risk": risk,
                "summary": summary,
                "changed_fields": ", ".join(sorted(item["label"] for item in info.values()))[:500],
                "values_json": json.dumps({"fields": info}, default=str),
                "old_text": (old_text or "")[:MAX_TEXT] or False,
                "new_text": (new_text or "")[:MAX_TEXT] or False,
                "unlocked": unlocked,
                "reason": reason_text,
                "review_state": "to_review" if needs_review else "none",
                "restore_of_id": restore_of or False,
                **client,
            })
        if not vals_list:
            return self.env["pcg.change"]
        changes = self.env["pcg.change"].sudo().create(vals_list)
        if restore_of:
            original = self.env["pcg.change"].sudo().browse(restore_of)
            original.restored_by_id = changes[:1]
            self._record_event("restore", res_model=records._name, summary=changes[:1].summary)
        alert_from = self._setting("alert_from", default="high")
        to_alert = changes.filtered(
            lambda c: c.source != "settings" and (
                (alert_from != "none" and RISK_ORDER[c.risk] >= RISK_ORDER.get(alert_from, 3)) or rule["alert"]))
        if to_alert:
            self._send_alert(changes=to_alert)
        return changes

    @api.model
    def _merge_into_same_save(self, records, rec_id, info, old_text, new_text):
        """Studio and some forms write the same record several times in one save. Keep one line for it:
        the values from before the first write and after the last one."""
        if not request:
            return False
        Change = self.env["pcg.change"].sudo()
        line = Change.search([
            ("user_id", "=", records.env.uid), ("res_model", "=", records._name), ("res_id", "=", rec_id),
            ("operation", "in", ("create", "update")), ("create_date", "=", self.env.cr.now()),
        ], order="id desc", limit=1)
        if not line:
            return False
        values = line._values().get("fields", {})
        for name, item in info.items():
            if name in values:
                values[name].update({"new": item["new"], "new_display": item["new_display"]})
            else:
                values[name] = item
        if line.operation == "update":
            values = {k: v for k, v in values.items() if v.get("old") != v.get("new")}
        vals = {
            "values_json": json.dumps({"fields": values}, default=str),
            "changed_fields": ", ".join(sorted(item["label"] for item in values.values()))[:500],
        }
        if new_text or old_text:
            vals["new_text"] = (new_text or "")[:MAX_TEXT] or False
            if not line.old_text and line.operation == "update":
                vals["old_text"] = (old_text or "")[:MAX_TEXT] or False
        line.write(vals)
        if line.operation == "update" and not values and (line.old_text or "") == (line.new_text or ""):
            # The writes of this save cancel each other out.
            line.unlink()
            return True
        line.summary = Change._describe(
            line.operation, line.record_name, KIND_LABELS.get(records._name, records._name), line.target_name,
            values, line.old_text, line.new_text, records._name)
        return True

    # ------------------------------------------------------------------ alerts

    @api.model
    def _alert_partners(self):
        ids = [int(x) for x in (self._setting("alert_user_ids") or "").split(",") if x.strip().isdigit()]
        users = self.env["res.users"].sudo().browse(ids).exists().filtered("active")
        return users.partner_id

    @api.model
    def _send_alert(self, changes=None, event=None):
        partners = self._alert_partners()
        if not partners:
            return
        body = self.env["ir.qweb"].sudo()._render(
            "prisma_customization_guard.alert_body",
            {"changes": changes or self.env["pcg.change"], "event": event, "base_url": self.get_base_url()},
        )
        subject = self.env._("Customization Guard: %s", event.summary if event else (
            changes[0].summary if len(changes) == 1 else self.env._("%s changes", len(changes))))
        self.env["mail.mail"].sudo().create({
            "subject": subject[:200],
            "body_html": body,
            "recipient_ids": [(6, 0, partners.ids)],
            "email_from": self.env.company.email_formatted or self.env.user.email_formatted,
            "auto_delete": True,
        })

    @api.model
    def _cron_digest(self):
        frequency = self._setting("digest", default="weekly")
        if frequency == "none":
            return
        now = fields.Datetime.now()
        last = self._setting("digest_last")
        days = 1 if frequency == "daily" else 7
        if last:
            last_dt = fields.Datetime.to_datetime(last)
            if now - last_dt < datetime.timedelta(days=days) - datetime.timedelta(hours=1):
                return
        since = now - datetime.timedelta(days=days)
        changes = self.env["pcg.change"].sudo().search([("date", ">=", since)])
        events = self.env["pcg.event"].sudo().search(
            [("date", ">=", since), ("event_type", "in", ("blocked", "lockout", "unlock_failed"))])
        partners = self._alert_partners()
        if partners and (changes or events or self._setting("digest_when_empty", "bool")):
            body = self.env["ir.qweb"].sudo()._render("prisma_customization_guard.digest_body", {
                "changes": changes, "events": events, "since": since, "base_url": self.get_base_url(),
                "to_review": self.env["pcg.change"].sudo().search_count([("review_state", "=", "to_review")]),
            })
            self.env["mail.mail"].sudo().create({
                "subject": self.env._("Customization Guard: %(count)s changes since %(date)s",
                                      count=len(changes), date=fields.Date.to_string(since.date())),
                "body_html": body,
                "recipient_ids": [(6, 0, partners.ids)],
                "email_from": self.env.company.email_formatted or False,
                "auto_delete": True,
            })
        self.env["ir.config_parameter"].sudo().set_str(PARAM % "digest_last", fields.Datetime.to_string(now))

    @api.model
    def _cron_retention(self):
        days = self._setting("retention_days", "int", 0)
        if days <= 0:
            return
        limit = fields.Datetime.subtract(fields.Datetime.now(), days=days)
        domain = [("date", "<", limit)]
        if self._setting("keep_high_risk", "bool", True):
            domain.append(("risk", "!=", "high"))
        domain.append(("review_state", "!=", "to_review"))
        self.env["pcg.change"].sudo().search(domain).unlink()
        self.env["pcg.event"].sudo().search([("date", "<", limit)]).unlink()


class PcgGuardedMixin(models.AbstractModel):
    """Added to every watched object. Calls the guard before and after each create, write and delete."""
    _name = "pcg.guarded.mixin"
    _description = "Customization Guard Hooks"

    def _pcg_keys(self):
        return {"%s:%s" % (self._name, rid) for rid in self.ids}

    def _pcg_rule(self):
        if "pcg.object" not in self.env:
            return None
        if self.env["pcg.guard"]._is_system_work(self):
            return None
        busy = self.env.context.get("pcg_busy")
        if busy and any(key.startswith(self._name + ":") for key in busy):
            # Odoo changing more records of the same object as a consequence of the change being recorded,
            # such as a view writing its arch or a field removing its copies on inheriting objects.
            return None
        return self.env["pcg.object"]._get_rule(self._name)

    def _pcg_busy(self):
        busy = set(self.env.context.get("pcg_busy") or ()) | self._pcg_keys()
        return self.with_context(pcg_busy=tuple(sorted(busy)))

    def _pcg_skip_record(self, vals=None):
        """Website pages and their copies change through the website editor, not by customizing."""
        if "website_id" in self._fields and self.env["pcg.guard"]._setting("ignore_website", "bool", True):
            if vals and vals.get("website_id"):
                return True
            if self and all(rec.website_id for rec in self.sudo()):
                return True
        if self._name == "ir.default" and vals is not None and vals.get("user_id"):
            return True
        if self._name == "ir.config_parameter" and \
                self.env["pcg.guard"]._request_path().startswith(LOGIN_PATHS):
            # Odoo stores the address of the database when an administrator signs in. That is not customizing.
            keys = {vals["key"]} if vals and vals.get("key") else set(self.sudo().mapped("key"))
            if keys and keys <= {"web.base.url"}:
                return True
        return False

    def _pcg_is_studio(self):
        return bool(self.env.context.get("studio")) or self.env["pcg.guard"]._request_path().startswith(STUDIO_PATHS)

    def _pcg_should_log(self, rule, studio):
        if not rule["log"]:
            return False
        if self.env.su and not studio and not self.env["pcg.guard"]._setting("log_sudo", "bool"):
            # Odoo writes these objects on its own when someone saves Settings or confirms a document.
            return False
        return True

    @api.model_create_multi
    def create(self, vals_list):
        rule = self._pcg_rule()
        if not rule or all(self._pcg_skip_record(vals) for vals in vals_list):
            return super().create(vals_list)
        guard = self.env["pcg.guard"]
        studio = self._pcg_is_studio()
        guard._check_lock(self, rule, "create", studio)
        records = super().create(vals_list)
        if self._pcg_should_log(rule, studio):
            keep = records.filtered(lambda r: not r._pcg_skip_record())
            if keep:
                guard._log(keep, "create", rule, after=guard._snapshot(keep, rule["fields"]), studio=studio)
        return records

    def write(self, vals):
        rule = self._pcg_rule()
        if not rule or not self or self._pcg_skip_record(vals):
            return super().write(vals)
        names = set(vals)
        if self._name == "ir.ui.view" and names & {"arch", "arch_base", "arch_db"}:
            names.add("arch_db")
        names &= rule["fields"]
        if not names:
            return super().write(vals)
        guard = self.env["pcg.guard"]
        studio = self._pcg_is_studio()
        guard._check_lock(self, rule, "write", studio)
        log = self._pcg_should_log(rule, studio)
        before = guard._snapshot(self, names) if log else None
        res = super(PcgGuardedMixin, self._pcg_busy()).write(vals)
        if log:
            self.invalidate_recordset(list(names & set(self._fields)))
            guard._log(self, "update", rule, before=before, after=guard._snapshot(self, names), studio=studio)
        return res

    def unlink(self):
        rule = self._pcg_rule()
        if not rule or not self or self._pcg_skip_record():
            return super().unlink()
        if self._name == "ir.model.fields":
            # Odoo adds the automatic copies of a custom field (on objects that inherit it) to the delete.
            own = self.sudo().filtered(lambda f: f.state == "manual")
            if own and own != self.sudo():
                own = self.browse(own.ids)
                return own._pcg_unlink_logged(rule, self)
        return self._pcg_unlink_logged(rule, self)

    def _pcg_unlink_logged(self, rule, everything):
        """Delete ``everything``, recording only the records in ``self``."""
        guard = self.env["pcg.guard"]
        studio = self._pcg_is_studio()
        guard._check_lock(self, rule, "unlink", studio)
        log = self._pcg_should_log(rule, studio)
        before, labels = None, {}
        if log:
            before = guard._snapshot(self, rule["fields"])
            for rec in self.sudo():
                labels[rec.id] = guard._record_label(rec)
                labels[("target", rec.id)] = guard._target(rec)
        res = super(PcgGuardedMixin, everything._pcg_busy()).unlink()
        if log:
            guard._log(self, "delete", rule, before=before, labels=labels, studio=studio)
        return res
