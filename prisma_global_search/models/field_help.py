"""Help text for every field people see on the Global Search screens, kept in one
place so the screens explain themselves."""
from odoo import fields, models


class GlobalSearchProviderHelp(models.Model):
    _inherit = "global.search.provider.config"

    name = fields.Char(help="What these records are called in the results, such as Contacts.")
    key = fields.Char(help="Technical name of this setup. It stays the same when the name changes.")
    model_id = fields.Many2one(help="The kind of record searched, such as Sales Order.")
    model_name = fields.Char(help="Technical name of the searched model.")
    family = fields.Char(help="Group of results this belongs to. Records of one family are shown together.")
    preset_key = fields.Char(help="The built-in setup this came from. Empty for one you made yourself.")
    preset_version = fields.Integer(help="Version of the built-in setup, used when the app is updated.")
    result_limit = fields.Integer(help="The most records of this kind that one search shows.")
    allow_quick_create = fields.Boolean(
        help="Typing the shortcut with the create sign, such as so+, opens a new record of this kind.")
    field_ids = fields.One2many(
        help="The fields searched and the ones shown in the result line. The weight decides which match ranks first.")
    attachment_field_ids = fields.Many2many(
        help="Attachment details that are searched too, such as the file name. The file content is never read.")
    relation_ids = fields.One2many(
        help="Linked records searched as well: a sales order is found by its customer's name, for example.")
    company_override_ids = fields.One2many(
        help="Switch this off, or change its limit, for one company only.")


class GlobalSearchFieldHelp(models.Model):
    _inherit = "global.search.field.config"

    field_id = fields.Many2one(help="The field of the record that is searched or shown.")
    field_type = fields.Selection(help="What kind of value the field holds.")
    use_in_search = fields.Boolean(help="Look for the typed words in this field. Off: only shown in the result.")
    match_mode = fields.Selection(
        help="How closely the field must match what was typed. Exact suits references, contains suits names.")
    weight = fields.Integer(help="Higher ranks a match in this field above a match in a field of lower weight.")
    display_role = fields.Selection(help="Where the value appears in the result line.")


class GlobalSearchRelationHelp(models.Model):
    _inherit = "global.search.relation.config"

    label = fields.Char(help="Shown in the result to say why it matched, such as Customer.")
    direction = fields.Selection(
        help="Follow a field of the record, or find records that point to it (the lines of an order, for example).")
    reverse_model_id = fields.Many2one(help="The records that point to this one.")
    reverse_field_id = fields.Many2one(help="Their field that points to this record.")
    max_records = fields.Integer(help="The most linked records looked at for one search.")


class GlobalSearchCompanyOverrideHelp(models.Model):
    _inherit = "global.search.company.override"

    company_id = fields.Many2one(help="The company this exception is for.")
    enabled = fields.Selection(help="As in Settings, or always on or off for this company.")


class GlobalSearchRuleHelp(models.Model):
    _inherit = "global.search.rule.config"

    name = fields.Char(help="Shown as the title of the tile or the question.")
    key = fields.Char(help="Technical name. It stays the same when the name changes.")
    kind = fields.Selection(help="A question people type in words, or a tile of work on the start screen.")
    provider_id = fields.Many2one(help="The kind of records it counts or lists.")
    provider_model_id = fields.Many2one(help="The model of those records.")
    severity = fields.Selection(help="The colour of the count on the tile: blue, orange or red.")
    condition_mode = fields.Selection(help="Records must meet every condition, or at least one.")
    condition_ids = fields.One2many(help="Which records it counts, such as Status is Posted and Due Date before today.")
    match_all_words = fields.Boolean(help="The question is recognised only when every word of a phrase is typed.")


class GlobalSearchConditionHelp(models.Model):
    _inherit = "global.search.rule.condition"

    field_id = fields.Many2one(help="The field the condition checks.")
    provider_model_id = fields.Many2one(help="The model of the records checked.")
    operator = fields.Selection(help="How the field is compared, such as equals or before.")
    value_source = fields.Selection(
        help="What it is compared with: a fixed value, today, the user who searches or their company.")
    day_offset = fields.Integer(help="Days added to today, or taken away when negative. 0 is today.")


class GlobalSearchReportHelp(models.Model):
    _inherit = "global.search.financial.report"

    name = fields.Char(help="Shown on the start screen. Leave empty to use the name of the report.")


class GlobalSearchAskHelpHelp(models.TransientModel):
    _inherit = "global.search.ask.help"

    topic = fields.Selection(help="What the question is about, so the answer comes from the right person.")
    message = fields.Text(help="Describe what you tried and what you expected to find.")
    email = fields.Char(help="The address your email goes to. Change it in Settings, under Ask for Help.")


class GlobalSearchStatHelp(models.Model):
    _inherit = "global.search.stat"

    query = fields.Char(help="What was typed, without saying who typed it.")
    searched_on = fields.Date(help="The day of these searches.")
    has_results = fields.Boolean(help="Off when the search found nothing: add a synonym or a searched field.")


class ResConfigSettingsHelp(models.TransientModel):
    _inherit = "res.config.settings"

    global_search_create_key = fields.Char(
        help="Typed after a shortcut to create a record, such as + in so+. One word or up to three symbols.")
    global_search_max_results_per_provider = fields.Integer(
        help="The most results of one kind, such as invoices, in one search.")
