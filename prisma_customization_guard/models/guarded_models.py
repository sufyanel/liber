"""Every object Customization Guard can watch gets the hooks of pcg.guarded.mixin."""
from odoo import models


class IrUiView(models.Model):
    _name = "ir.ui.view"
    _inherit = ["ir.ui.view", "pcg.guarded.mixin"]


class IrModel(models.Model):
    _name = "ir.model"
    _inherit = ["ir.model", "pcg.guarded.mixin"]


class IrModelFields(models.Model):
    _name = "ir.model.fields"
    _inherit = ["ir.model.fields", "pcg.guarded.mixin"]


class IrModelFieldsSelection(models.Model):
    _name = "ir.model.fields.selection"
    _inherit = ["ir.model.fields.selection", "pcg.guarded.mixin"]


class IrUiMenu(models.Model):
    _name = "ir.ui.menu"
    _inherit = ["ir.ui.menu", "pcg.guarded.mixin"]


class IrActionsActWindow(models.Model):
    _name = "ir.actions.act_window"
    _inherit = ["ir.actions.act_window", "pcg.guarded.mixin"]


class IrActionsServer(models.Model):
    _name = "ir.actions.server"
    _inherit = ["ir.actions.server", "pcg.guarded.mixin"]


class IrActionsReport(models.Model):
    _name = "ir.actions.report"
    _inherit = ["ir.actions.report", "pcg.guarded.mixin"]


class BaseAutomation(models.Model):
    _name = "base.automation"
    _inherit = ["base.automation", "pcg.guarded.mixin"]


class IrCron(models.Model):
    _name = "ir.cron"
    _inherit = ["ir.cron", "pcg.guarded.mixin"]


class IrAccess(models.Model):
    _name = "ir.access"
    _inherit = ["ir.access", "pcg.guarded.mixin"]


class ResGroups(models.Model):
    _name = "res.groups"
    _inherit = ["res.groups", "pcg.guarded.mixin"]


class ResUsers(models.Model):
    _name = "res.users"
    _inherit = ["res.users", "pcg.guarded.mixin"]


class IrConfigParameter(models.Model):
    _name = "ir.config_parameter"
    _inherit = ["ir.config_parameter", "pcg.guarded.mixin"]


class MailTemplate(models.Model):
    _name = "mail.template"
    _inherit = ["mail.template", "pcg.guarded.mixin"]


class IrDefault(models.Model):
    _name = "ir.default"
    _inherit = ["ir.default", "pcg.guarded.mixin"]
