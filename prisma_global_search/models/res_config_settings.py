from odoo import _, api, fields, models
from odoo.exceptions import ValidationError

from . import search_text
from .res_users import CREATE_MODES, CREATE_PARAM, stored_create_key


class ResConfigSettings(models.TransientModel):
    _inherit = "res.config.settings"

    global_search_min_query_length = fields.Integer(
        string="Characters Before It Searches",
        default=2,
        config_parameter="prisma_global_search.min_query_length",
        help="Minimum characters required before search is executed.",
    )
    global_search_max_results = fields.Integer(
        string="Results in One Search",
        default=25,
        config_parameter="prisma_global_search.max_results",
        help="Maximum records returned by one search request.",
    )
    global_search_max_results_per_provider = fields.Integer(
        string="Results of One Kind",
        default=10,
        config_parameter="prisma_global_search.max_results_per_provider",
    )
    global_search_create_mode = fields.Selection(
        CREATE_MODES, string="Create a Record", default="text", required=True,
        help="After a document shortcut such as so. Everyone can choose another way in their preferences.",
    )
    global_search_create_key = fields.Char(string="Create Sign", default=search_text.CREATE_KEY)
    global_search_keep_statistics = fields.Boolean(
        string="Search Analysis", default=True,
        config_parameter="prisma_global_search.keep_statistics",
        help="Count what people search and how many results they get, without saying who. "
             "Searches that find nothing show which words to add as synonyms. Kept 180 days.",
    )
    global_search_help_email = fields.Char(
        string="Help Email",
        config_parameter="prisma_global_search.help_email",
        help="Where Ask for Help writes to. It opens an email in your own mail program; nothing is sent by Odoo.",
    )

    @api.constrains(
        "global_search_min_query_length",
        "global_search_max_results",
        "global_search_max_results_per_provider",
    )
    def _check_enterprise_search_settings(self):
        for settings in self:
            if not 1 <= settings.global_search_min_query_length <= 20:
                raise ValidationError(_("The number of characters before it searches must be between 1 and 20."))
            if not 1 <= settings.global_search_max_results <= 100:
                raise ValidationError(_("The results in one search must be between 1 and 100."))
            if not 1 <= settings.global_search_max_results_per_provider <= 50:
                raise ValidationError(_("The results of one kind must be between 1 and 50."))

    @api.model
    def get_values(self):
        values = super().get_values()
        press, text = search_text.split_create_key(self.env["res.users"]._global_search_default_create_key())
        values.update(global_search_create_mode=press or "text", global_search_create_key=text)
        return values

    def set_values(self):
        super().set_values()
        self.env["ir.config_parameter"].sudo().set_str(CREATE_PARAM, stored_create_key(
            self.env, self.global_search_create_mode, self.global_search_create_key) or search_text.CREATE_KEY)
