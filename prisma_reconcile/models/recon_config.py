import re

from odoo import api, fields, models
from odoo.exceptions import ValidationError


def make_code(text):
    code = re.sub(r'[^a-z0-9]+', '_', (text or '').lower()).strip('_')
    return code or 'value'


class ReconCategory(models.Model):
    _name = 'recon.category'
    _description = 'Reconciliation Category'
    _order = 'sequence, name'

    name = fields.Char(required=True, translate=True)
    sequence = fields.Integer(default=10)
    color = fields.Integer()
    description = fields.Text(translate=True)
    active = fields.Boolean(default=True)
    comparison_count = fields.Integer(compute='_compute_comparison_count')

    def _compute_comparison_count(self):
        data = dict(self.env['recon.comparison']._read_group(
            [('category_id', 'in', self.ids)], ['category_id'], ['__count']))
        for rec in self:
            rec.comparison_count = data.get(rec, 0)


class ReconReason(models.Model):
    _name = 'recon.reason'
    _description = 'Reason for a Difference'
    _order = 'sequence, name'

    name = fields.Char(required=True, translate=True)
    code = fields.Char(help='Short code shown in exports and the working paper.')
    sequence = fields.Integer(default=10)
    color = fields.Integer()
    description = fields.Text(translate=True, help='What this reason means and what is usually done about it.')
    category_id = fields.Many2one('recon.category', help='Leave empty to offer the reason everywhere.')
    resolution = fields.Selection([
        ('explained', 'Explained, no action'),
        ('to_fix', 'Needs a correction'),
        ('accepted', 'Accepted difference'),
    ], default='explained', required=True,
        help='The resolution given to a line when this reason is chosen.')
    active = fields.Boolean(default=True)


class ReconKey(models.Model):
    _name = 'recon.key'
    _description = 'Key Part of a Comparison'
    _order = 'sequence, id'

    comparison_id = fields.Many2one('recon.comparison', required=True, ondelete='cascade', index=True)
    sequence = fields.Integer(default=10)
    name = fields.Char(required=True, help='What this part of the key is, for example Account, Partner or Product.')
    ignore_case = fields.Boolean(default=True)
    trim = fields.Boolean(string='Trim spaces', default=True)
    remove_spaces = fields.Boolean(help='Remove every space, for example in VAT or IBAN numbers.')
    remove_punctuation = fields.Boolean(help='Remove dots, dashes, slashes and similar characters.')
    strip_zeros = fields.Boolean(string='Remove leading zeros', help='0001200 and 1200 become the same key.')
    regex = fields.Char(string='Keep only (regular expression)',
                        help='Keep only the part matched by this expression, for example ^\\d{4} for the first four '
                             'digits of an account code. If there is a group in the expression, the first group is kept.')
    empty_label = fields.Char(default='(empty)', translate=True)

    @api.constrains('regex')
    def _check_regex(self):
        for rec in self.filtered('regex'):
            try:
                re.compile(rec.regex)
            except re.error as exc:
                raise ValidationError(self.env._('The expression "%(rx)s" is not valid: %(err)s', rx=rec.regex, err=exc))

    def normalize(self, value):
        """Turn a raw key value into the text that is compared."""
        self.ensure_one()
        if value is None or value is False:
            return ''
        text = str(value)
        if self.trim:
            text = text.strip()
        if self.ignore_case:
            text = text.lower()
        if self.remove_spaces:
            text = re.sub(r'\s+', '', text)
        if self.remove_punctuation:
            text = re.sub(r'[^\w\s,]', '', text)
        if self.regex:
            m = re.search(self.regex, text)
            if m:
                text = m.group(1) if m.groups() else m.group(0)
        if self.strip_zeros:
            stripped = text.lstrip('0')
            text = stripped if stripped else ('0' if text else '')
        return text


class ReconMeasure(models.Model):
    _name = 'recon.measure'
    _description = 'Measure Compared'
    _order = 'sequence, id'

    comparison_id = fields.Many2one('recon.comparison', required=True, ondelete='cascade', index=True)
    sequence = fields.Integer(default=10)
    name = fields.Char(required=True, help='For example Balance, Quantity, Value or Number of records.')
    code = fields.Char(compute='_compute_code', store=True, readonly=False)
    kind = fields.Selection([
        ('amount', 'Amount'),
        ('quantity', 'Quantity'),
        ('count', 'Count'),
        ('other', 'Other number'),
    ], default='amount', required=True,
        help='Amounts can be converted to the comparison currency; counts are shown without decimals.')
    digits = fields.Integer(default=2, help='Decimals used to round values before comparing and to show them.')
    tolerance_abs = fields.Float(string='Tolerance (amount)', help='Differences up to this amount count as matched.')
    tolerance_pct = fields.Float(string='Tolerance (%)', help='Differences up to this percentage of the base value count as matched.')
    is_primary = fields.Boolean(string='Main measure', help='Shown in the lists, totals and alerts. The first measure is used when none is marked.')
    alert_threshold = fields.Float(help='Alerts are sent only when the total absolute difference of this measure is above this amount.')

    @api.depends('name')
    def _compute_code(self):
        for rec in self:
            if not rec.code:
                rec.code = make_code(rec.name)

    def within_tolerance(self, base, diff):
        self.ensure_one()
        diff = abs(diff)
        limit = max(self.tolerance_abs or 0.0, abs(base or 0.0) * (self.tolerance_pct or 0.0) / 100.0)
        return diff <= limit + 0.5 * 10 ** -(max(self.digits, 0) + 1)


class ReconKeyMap(models.Model):
    _name = 'recon.key.map'
    _description = 'Key Value Mapping'
    _order = 'source_id, key_id, from_value'

    comparison_id = fields.Many2one('recon.comparison', required=True, ondelete='cascade', index=True)
    source_id = fields.Many2one('recon.source', domain="[('comparison_id', '=', comparison_id)]",
                                help='Translate the values of this source. Leave empty to translate every source.')
    key_id = fields.Many2one('recon.key', domain="[('comparison_id', '=', comparison_id)]", required=True)
    from_value = fields.Char(required=True, help='The value as it comes from the source (before normalisation).')
    to_value = fields.Char(required=True, help='The value it should be compared as. Several values can map to one.')
    note = fields.Char()


class ReconMatchRule(models.Model):
    _name = 'recon.match.rule'
    _description = 'Transaction Matching Rule'
    _order = 'sequence, id'

    comparison_id = fields.Many2one('recon.comparison', required=True, ondelete='cascade', index=True)
    sequence = fields.Integer(default=10)
    name = fields.Char(required=True)
    active = fields.Boolean(default=True)
    use_key = fields.Boolean(string='Same key', default=True, help='Both sides must have the same key (for example the same partner).')
    reference_mode = fields.Selection([
        ('none', 'Not used'),
        ('equal', 'Equal'),
        ('contains', 'One contains the other'),
        ('similar', 'Similar'),
    ], default='none', required=True)
    similarity = fields.Integer(default=80, help='Minimum similarity in percent when the reference mode is Similar.')
    amount_tolerance = fields.Float(help='Largest difference between the amounts that still matches.')
    date_window = fields.Integer(string='Date window (days)', default=0,
                                 help='Largest number of days between the two dates. Use -1 to ignore dates.')
    group_mode = fields.Selection([
        ('one_one', 'One to one'),
        ('many_one', 'Several compared lines to one base line'),
        ('one_many', 'One compared line to several base lines'),
    ], default='one_one', required=True)
    max_group = fields.Integer(string='Largest group', default=3,
                               help='Largest number of lines combined in one match. Higher values are slower.')


class ReconExplainer(models.Model):
    _name = 'recon.explainer'
    _description = 'Explainer (search for usual causes)'
    _order = 'sequence, id'

    comparison_id = fields.Many2one('recon.comparison', required=True, ondelete='cascade', index=True)
    sequence = fields.Integer(default=10)
    name = fields.Char(required=True, help='What this explainer looks for, in plain words.')
    active = fields.Boolean(default=True)
    reason_id = fields.Many2one('recon.reason', required=True)
    model_id = fields.Many2one('ir.model', required=True, ondelete='cascade',
                               domain="[('transient', '=', False)]")
    model_name = fields.Char(related='model_id.model', string='Model name')
    domain = fields.Char(default='[]',
                         help='Records that could explain a difference. You can use date_from, date_to, company_ids '
                              'and the comparison keys in the domain.')
    date_path = fields.Char(string='Date field', help='Filter the records on the run period with this field.')
    period_filter = fields.Selection([
        ('period', 'Inside the period'),
        ('as_of', 'Up to the end of the period'),
        ('none', 'No date filter'),
    ], default='period', required=True)
    company_path = fields.Char(string='Company field', default='company_id')
    key_paths = fields.Char(help='Fields giving the key of each record, separated by commas, in the order of the '
                                 'comparison keys. Leave empty to report the findings for the whole run.')
    amount_path = fields.Char(string='Amount field', help='Field totalled to see if the records explain the difference. '
                                                       'Leave empty to only count the records.')
    factor = fields.Float(default=1.0, help='Multiply the amount, for example -1 to turn credits into positive values.')
    auto_explain = fields.Boolean(default=True,
                                  help='When the records found total the difference of a line, set the line to explained.')
    help_text = fields.Text(string='What to do', translate=True,
                            help='Advice shown with the findings, for example how to correct the records.')
