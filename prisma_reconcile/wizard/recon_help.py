"""Plain language help for the dialogs."""
from odoo import fields, models


class ReconAssistantHelp(models.TransientModel):
    _inherit = 'recon.assistant'

    date_from = fields.Date(help='First day of the custom period.')
    date_to = fields.Date(help='Last day of the custom period.')
    name = fields.Char(help='Name shown on the Overview.')
    path = fields.Selection(help='Start from a ready-made check, or answer a few questions to build your own.')
    period_mode = fields.Selection(help='What happened during the period (sales, invoices, moves) or balances at its end (accounts, stock).')
    period_preset = fields.Selection(help='Period that Check Now checks. You can check any other period later.')
    sentence = fields.Html(help='What will be compared.')
    template_id = fields.Many2one(help='A ready-made check that fits your apps.')
    template_summary = fields.Char(help='What this check compares.')
    sidea_choice_help = fields.Char(help='What this list contains.')
    sideb_choice_help = fields.Char(help='What this list contains.')
    sidea_col_credit = fields.Char(help='Title of the credit column.')
    sideb_col_credit = fields.Char(help='Title of the credit column.')
    sidea_col_debit = fields.Char(help='Title of the debit column.')
    sideb_col_debit = fields.Char(help='Title of the debit column.')
    sidea_constant = fields.Float(help='The amount the first list should agree with, for example 0.')
    sideb_constant = fields.Float(help='The amount the second list should be, for example 0.')
    sidea_custom_amount = fields.Char(help='Field that is added up.')
    sideb_custom_amount = fields.Char(help='Field that is added up.')
    sidea_custom_date = fields.Char(help='Field used for the period.')
    sideb_custom_date = fields.Char(help='Field used for the period.')
    sidea_custom_per = fields.Char(help='Field the lists are lined up by.')
    sideb_custom_per = fields.Char(help='Field the lists are lined up by.')
    sidea_file_columns = fields.Char(help='Column titles found in the file.')
    sideb_file_columns = fields.Char(help='Column titles found in the file.')
    sidea_file_data = fields.Binary(help='A CSV or Excel file.')
    sideb_file_data = fields.Binary(help='A CSV or Excel file.')
    sidea_model_id = fields.Many2one(help='Which kind of Odoo record is read.')
    sideb_model_id = fields.Many2one(help='Which kind of Odoo record is read.')
    sidea_remote_db = fields.Char(help='Database name of the other Odoo.')
    sideb_remote_db = fields.Char(help='Database name of the other Odoo.')
    sidea_remote_login = fields.Char(help='Login of the user in the other Odoo.')
    sideb_remote_login = fields.Char(help='Login of the user in the other Odoo.')
    sidea_report_id = fields.Many2one(help='Accounting report to read.')
    sideb_report_id = fields.Many2one(help='Accounting report to read.')

class ReconRunWizardHelp(models.TransientModel):
    _inherit = 'recon.run.wizard'

    comparison_ids = fields.Many2many(help='Reconciliations to check. Leave empty to check all of them.')
    date_from = fields.Date(help='First day of the period.')
    date_to = fields.Date(help='Last day of the period.')
    period_preset = fields.Selection(help='Period to check.')
