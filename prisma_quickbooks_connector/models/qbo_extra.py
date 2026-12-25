import functools
import time

from odoo import api, fields, models, modules

from ..lib.client import quote


ITEM_TYPES = [('Service', 'Service'), ('NonInventory', 'Non-inventory'), ('Inventory', 'Inventory (quantity tracked)')]

# QuickBooks' own list of US sales tax exemption reasons (TaxExemptionReasonId)
TAX_EXEMPTIONS = [
    ('1', 'Federal government'), ('2', 'State government'), ('3', 'Local government'), ('4', 'Tribal government'),
    ('5', 'Charitable organization'), ('6', 'Religious organization'), ('7', 'Educational organization'),
    ('8', 'Hospital'), ('9', 'Resale'), ('10', 'Direct pay permit'), ('11', 'Multiple points of use'),
    ('12', 'Direct mail'), ('13', 'Agricultural production'), ('14', 'Industrial production / manufacturing'),
    ('15', 'Foreign diplomat'),
]

SCHEDULES = [
    ('queue', 'Work through the queue'),
    ('send', 'Look for documents not sent yet'),
    ('changes', 'Check QuickBooks for changes'),
    ('lists', 'Read accounts, taxes and lists again'),
    ('balances', 'Compare open balances and totals'),
    ('summaries', 'Send journal summaries'),
    ('keep_alive', 'Keep the connection alive'),
    ('daily_mail', 'Daily summary mail'),
]


class QboWarehouseMap(models.Model):
    """Which QuickBooks location a warehouse stands for, when locations follow the warehouse."""
    _name = 'qbo.warehouse.map'
    _description = 'QuickBooks Location of a Warehouse'

    connection_id = fields.Many2one('qbo.connection', 'QuickBooks company', required=True, ondelete='cascade',
                                    index=True,
                                    help='The QuickBooks company this record belongs to.')
    company_id = fields.Many2one(related='connection_id.company_id', store=True)
    warehouse_id = fields.Many2one('stock.warehouse', 'Warehouse', required=True, ondelete='cascade',
                                   domain="[('company_id', '=', company_id)]",
                                   help='Odoo warehouse whose orders are sent with the QuickBooks location of this '
                                        'line.')
    location_id = fields.Many2one('qbo.dimension.map', 'QuickBooks location', ondelete='set null',
                                  domain="[('connection_id', '=', connection_id), ('kind', '=', 'location')]",
                                  help='Empty: press Make in QuickBooks to add a location named after the warehouse.')

    _one_per_warehouse = models.Constraint('unique(connection_id, warehouse_id)',
                                           'A warehouse has one QuickBooks location.')

    def action_make_location(self):
        """Make a QuickBooks location named after the warehouse, or link one of that name."""
        Dim = self.env['qbo.dimension.map']
        for row in self.filtered(lambda r: not r.location_id):
            connection = row.connection_id
            client = connection._client()
            name = (row.warehouse_id.name or '').replace(':', '-')[:100]
            found = client.find('Department', f"Name = '{quote(name)}'")
            data = found[0] if found else client.create('Department', {'Name': name})
            location = Dim.search([('connection_id', '=', connection.id), ('kind', '=', 'location'),
                                   ('qbo_id', '=', str(data['Id']))], limit=1)
            if not location:
                location = Dim.create({'connection_id': connection.id, 'kind': 'location', 'qbo_id': str(data['Id']),
                                       'name': data.get('Name') or name,
                                       'full_name': data.get('FullyQualifiedName') or name})
            row.location_id = location
        return True

    @api.model
    def location_for(self, connection, warehouse):
        if not warehouse:
            return False
        row = self.search([('connection_id', '=', connection.id), ('warehouse_id', '=', warehouse.id)], limit=1)
        return row.location_id.qbo_id or False


class QboScheduleRun(models.Model):
    """When each schedule last ran, whether it worked and how long it took."""
    _name = 'qbo.schedule.run'
    _description = 'QuickBooks Schedule Health'
    _order = 'schedule'

    schedule = fields.Selection(SCHEDULES, required=True, index=True, help='Which schedule this line follows.')
    last_run = fields.Datetime('Last run', readonly=True, help='When the schedule last ran.')
    last_success = fields.Datetime('Last worked', readonly=True, help='When it last ran without a problem.')
    duration_ms = fields.Integer('Time taken (ms)', readonly=True, help='How long the last run took.')
    status = fields.Selection([('ok', 'Worked'), ('paused', 'Paused'), ('failed', 'Failed')], readonly=True,
                              help='Fine, or failed at the last run.')
    last_error = fields.Text('Last problem', readonly=True, help='What went wrong at the last failed run.')
    run_count = fields.Integer('Runs', readonly=True, help='Number of runs.')
    fail_count = fields.Integer('Failures in a row', readonly=True,
                                help='Runs that failed one after the other; back to 0 after a good run.')

    _one_per_schedule = models.Constraint('unique(schedule)', 'One row per schedule.')

    @api.model
    def note(self, schedule, status='ok', error=False, duration_ms=0):
        """Store the result in its own transaction, so a failed run is still recorded."""
        params = (schedule, status, status, error or None, duration_ms, status, self.env.uid, self.env.uid)
        if modules.module.current_test:
            self._write_note(self.env.cr, params)
        else:
            with self.env.registry.cursor() as cr:
                self._write_note(cr, params)
        self.env.invalidate_all()

    @api.model
    def _write_note(self, cr, params):
        cr.execute("""
            INSERT INTO qbo_schedule_run (schedule, last_run, last_success, status, last_error, duration_ms,
                                          run_count, fail_count, create_date, write_date, create_uid, write_uid)
            VALUES (%s, now() at time zone 'UTC',
                    CASE WHEN %s = 'failed' THEN NULL ELSE now() at time zone 'UTC' END,
                    %s, %s, %s, 1, CASE WHEN %s = 'failed' THEN 1 ELSE 0 END,
                    now() at time zone 'UTC', now() at time zone 'UTC', %s, %s)
            ON CONFLICT (schedule) DO UPDATE SET
                last_run = EXCLUDED.last_run,
                last_success = COALESCE(EXCLUDED.last_success, qbo_schedule_run.last_success),
                status = EXCLUDED.status, last_error = EXCLUDED.last_error, duration_ms = EXCLUDED.duration_ms,
                run_count = qbo_schedule_run.run_count + 1,
                fail_count = CASE WHEN EXCLUDED.status = 'failed' THEN qbo_schedule_run.fail_count + 1 ELSE 0 END,
                write_date = EXCLUDED.write_date
        """, params)


def tracked(schedule):
    """Decorator for the methods schedules call: notes each run in Schedule health.
    A method returning 'paused' is noted as paused."""
    def deco(func):
        @functools.wraps(func)
        def wrapper(self, *args, **kwargs):
            Run = self.env['qbo.schedule.run']
            start = time.monotonic()
            try:
                result = func(self, *args, **kwargs)
            except Exception as exc:
                Run.note(schedule, 'failed', str(exc)[:2000], int((time.monotonic() - start) * 1000))
                raise
            Run.note(schedule, 'paused' if result == 'paused' else 'ok', False, int((time.monotonic() - start) * 1000))
            return result
        return wrapper
    return deco


class QboIgnoreWizard(models.TransientModel):
    _name = 'qbo.ignore.wizard'
    _description = 'Ignore QuickBooks Jobs'

    job_ids = fields.Many2many('qbo.job', string='Jobs', help='Jobs to mark as ignored.')
    reason = fields.Text('Why', required=True, help='Kept on each job, so others know why it was left.')

    @api.model
    def default_get(self, fields_list):
        vals = super().default_get(fields_list)
        ids = self.env.context.get('active_ids') or []
        if self.env.context.get('active_model') == 'qbo.job' and ids:
            vals['job_ids'] = [(6, 0, ids)]
        return vals

    def action_confirm(self):
        jobs = self.job_ids.filtered(lambda j: j.state != 'done')
        jobs.action_ignore(reason=self.reason)
        return {'type': 'ir.actions.act_window_close'}


class ProductCategory(models.Model):
    _inherit = 'product.category'

    qbo_item_type = fields.Selection(ITEM_TYPES, 'QuickBooks item type',
                                     help='Type of the QuickBooks items made for the products of this category. '
                                          'Empty: services stay services and stored products follow the QuickBooks '
                                          'company option.')


class ProductTemplate(models.Model):
    _inherit = 'product.template'

    qbo_item_type = fields.Selection(ITEM_TYPES, 'QuickBooks item type',
                                     help='Overrides the category. Empty: from the category, then the QuickBooks '
                                          'company option.')


class ResPartner(models.Model):
    _inherit = 'res.partner'

    qbo_tax_exemption = fields.Selection(TAX_EXEMPTIONS, 'US sales tax exemption',
                                         help='For US QuickBooks companies: the customer is sent as not taxable with '
                                              'this reason, and QuickBooks charges it no sales tax.')
    qbo_gst_type = fields.Selection([
        ('GST_REG_REG', 'Registered business, regular'),
        ('GST_REG_COMP', 'Registered business, composition'),
        ('GST_UNREG', 'Unregistered business'),
        ('CONSUMER', 'Consumer'),
        ('OVERSEAS', 'Overseas'),
        ('SEZ', 'Special economic zone'),
        ('DEEMED', 'Deemed exports'),
    ], 'India GST registration',
        help='GST registration type QuickBooks India keeps on the customer or vendor. Empty: registered when the '
             'contact has a GSTIN, consumer in India, overseas outside India.')
    qbo_resale_number = fields.Char('Resale certificate number',
                                    help='Sent to QuickBooks with the Resale exemption.')
