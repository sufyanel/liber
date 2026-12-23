import json
import logging
import time
from datetime import timedelta

from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError

from ..lib.client import ShopifyError, gid_to_id

_logger = logging.getLogger(__name__)

# limits and waits come from Settings > Shopify (model shopify.config)
TRANSIENT_KINDS = {'timeout', 'network', 'rate_limit', 'shopify_down', 'stale_quantity'}

FIX_HINTS = {
    'product_missing': 'Import or link the product in Odoo (Shopify > Products), or switch on '
                       '"Create missing products" on the store, then press Retry.',
    'customer_missing': 'Set a fallback customer on the store, or switch on "Create customers", then press Retry.',
    'total_mismatch': 'Compare the taxes of the Shopify order with the Odoo taxes it used. Fix the tax '
                      'settings (price included or not, rate), then press Retry.',
    'auth': 'Check the credentials on the store and that the app has the scopes listed in the guide.',
    'config': 'Check the shop domain and API version on the store.',
    'rejected': 'Shopify refused the data. Read the message, correct the record in Odoo and press Retry.',
    'not_stocked': 'Stock the product at that location in Shopify (Inventory > location), then send stock again.',
    'confirmed_changed': 'The order was changed in Shopify after it was confirmed in Odoo. Update the '
                         'Odoo order by hand, then mark the job done.',
    'cannot_cancel': 'The order is cancelled in Shopify but Odoo already delivered or invoiced it. '
                     'Create the return or credit note by hand.',
    'on_hold': 'Shopify rates this order as risky. Check it in Shopify; if it is fine, open the order and '
               'press Run Shopify workflow, then mark this job done.',
    'unexpected': 'An error in Odoo stopped the job. Read the message; if it repeats, send it to support.',
    'timeout': 'Shopify was slow. The job is retried on its own.',
    'rate_limit': 'Shopify asked to slow down. The job is retried on its own.',
}


class LogBuffer:
    """API log lines of one job, kept outside the job's savepoint. A plain object because the
    environment context does not keep lists as they are."""

    def __init__(self):
        self.lines = []


class NeedsAttention(str):
    """A job result that succeeded but still needs a person (for example a held order)."""

    def __new__(cls, text, kind):
        obj = super().__new__(cls, text)
        obj.kind = kind
        return obj


class JobError(Exception):
    """A business problem the job cannot solve by retrying."""

    def __init__(self, message, kind='unexpected', retry=False):
        super().__init__(message)
        self.kind = kind
        self.retry = retry


class ShopifyJob(models.Model):
    _name = 'shopify.job'
    _description = 'Shopify Job'
    _order = 'priority desc, id'
    _rec_name = 'display_label'

    store_id = fields.Many2one('shopify.store', required=True, ondelete='cascade', index=True)
    company_id = fields.Many2one(related='store_id.company_id', store=True)
    kind = fields.Selection(string='Type', selection=[
        ('product', 'Import product'),
        ('order', 'Import order'),
        ('fulfillment', 'Send shipment'),
        ('customer', 'Import customer'),
        ('payout', 'Import payout'),
        ('cancel', 'Cancel order in Shopify'),
    ], required=True, index=True)
    shopify_id = fields.Char('Shopify ID', index=True)
    shopify_ref = fields.Char('Shopify number', compute='_compute_ref')
    display_label = fields.Char(compute='_compute_ref')
    reference = fields.Char(help='Order name or product title, when known')
    payload = fields.Text()
    topic = fields.Char(help='Webhook topic that created the job, if any')
    priority = fields.Integer(default=0)
    state = fields.Selection([
        ('pending', 'Pending'),
        ('running', 'Running'),
        ('done', 'Done'),
        ('attention', 'Needs attention'),
        ('cancel', 'Ignored'),
    ], 'Status', default='pending', required=True, index=True)
    attempts = fields.Integer(readonly=True)
    transient_count = fields.Integer('Timeouts', readonly=True)
    next_try = fields.Datetime(default=fields.Datetime.now, index=True)
    started_at = fields.Datetime(readonly=True)
    done_at = fields.Datetime(readonly=True)
    error_kind = fields.Selection(string='Problem', selection=[
        ('product_missing', 'Product not found'),
        ('on_hold', 'Held for review'),
        ('customer_missing', 'No customer'),
        ('total_mismatch', 'Totals differ'),
        ('auth', 'Access refused'),
        ('config', 'Store settings'),
        ('rejected', 'Refused by Shopify'),
        ('not_stocked', 'Not stocked at location'),
        ('confirmed_changed', 'Changed after confirmation'),
        ('cannot_cancel', 'Cannot cancel'),
        ('timeout', 'Timeout'),
        ('network', 'Network'),
        ('rate_limit', 'Rate limit'),
        ('shopify_down', 'Shopify unavailable'),
        ('stale_quantity', 'Stock changed meanwhile'),
        ('api_error', 'API error'),
        ('unexpected', 'Unexpected error'),
    ], index=True)
    message = fields.Text()
    fix_hint = fields.Text(compute='_compute_fix_hint')
    res_model = fields.Char(readonly=True)
    res_id = fields.Many2oneReference(model_field='res_model', readonly=True)
    note = fields.Text('Result')

    def _compute_ref(self):
        labels = dict(self._fields['kind'].selection)
        for job in self:
            job.shopify_ref = gid_to_id(job.shopify_id)
            job.display_label = f"{labels.get(job.kind, job.kind)} {job.reference or job.shopify_ref or ''}".strip()

    @api.depends('error_kind')
    def _compute_fix_hint(self):
        for job in self:
            job.fix_hint = FIX_HINTS.get(job.error_kind or '', '')

    # ------------------------------------------------------------------ queueing
    @api.model
    def enqueue(self, store, kind, shopify_id, payload=None, reference=None, topic=None, priority=0):
        """Create a job, or refresh the open job for the same record."""
        payload_text = json.dumps(payload) if payload is not None and not isinstance(payload, str) else payload
        open_job = self.search([
            ('store_id', '=', store.id), ('kind', '=', kind), ('shopify_id', '=', shopify_id),
            ('state', 'in', ('pending', 'attention')),
        ], limit=1)
        if open_job:
            vals = {'next_try': fields.Datetime.now(), 'state': 'pending', 'priority': max(priority, open_job.priority)}
            if payload_text is not None:
                vals['payload'] = payload_text
            if reference:
                vals['reference'] = reference
            if topic:
                vals['topic'] = topic
            open_job.write(vals)
            return open_job
        return self.create({
            'store_id': store.id, 'kind': kind, 'shopify_id': shopify_id, 'payload': payload_text,
            'reference': reference, 'topic': topic, 'priority': priority,
        })

    @api.model
    def _trigger_worker(self):
        cron = self.env.ref('prisma_shopify_connector.cron_process_jobs', raise_if_not_found=False)
        if cron and cron.sudo().active:
            cron.sudo()._trigger()

    def payload_data(self):
        self.ensure_one()
        if not self.payload:
            return None
        try:
            return json.loads(self.payload)
        except ValueError:
            return None

    def link_record(self, record):
        self.ensure_one()
        self.write({'res_model': record._name, 'res_id': record.id})

    # ------------------------------------------------------------------ running
    def _handler(self):
        return {
            'product': self.env['shopify.product.import']._process_job,
            'order': self.env['shopify.order.import']._process_job,
            'fulfillment': self.env['shopify.fulfillment.export']._process_job,
            'customer': self.env['shopify.customer.sync']._process_job,
            'payout': self.env['shopify.payout.import']._process_job,
            'cancel': self.env['shopify.order.import']._process_cancel_job,
        }[self.kind]

    def run(self):
        """Process the given jobs now, one savepoint each. Returns the number done."""
        done = 0
        for job in self:
            if job.state not in ('pending', 'attention', 'running'):
                continue
            job._run_one()
            done += job.state == 'done'
        return done

    def _run_one(self):
        self.ensure_one()
        self.write({'state': 'running', 'started_at': fields.Datetime.now()})
        # sync work creates products, taxes, payments: it runs with full rights in the
        # company of the store, whoever pressed the button
        log_buffer = LogBuffer()
        job = self.sudo().with_company(self.store_id.company_id).with_context(shopify_log_buffer=log_buffer)
        note = None
        failed = True
        try:
            with self.env.cr.savepoint():
                note = job._handler()(job)
            failed = False
        except ShopifyError as exc:
            self._fail(exc.kind, str(exc), transient=exc.retryable or exc.kind in TRANSIENT_KINDS)
        except JobError as exc:
            self._fail(exc.kind, str(exc), final=not exc.retry)
        except (UserError, ValidationError) as exc:
            self._fail('rejected' if self.kind == 'fulfillment' else 'unexpected', str(exc), final=True)
        except Exception as exc:  # keep the queue alive, the error is logged with its trace
            _logger.exception('Shopify job %s failed', self.id)
            self._fail('unexpected', f'{type(exc).__name__}: {exc}')
        finally:
            if log_buffer.lines:
                self.env['shopify.api.log'].sudo().create(log_buffer.lines)
        if failed:
            return
        if isinstance(note, NeedsAttention):
            self.write({'state': 'attention', 'error_kind': note.kind, 'message': str(note), 'note': str(note)})
            self._warn_responsible()
            return
        self.write({'state': 'done', 'done_at': fields.Datetime.now(), 'error_kind': False,
                    'message': False, 'note': note if isinstance(note, str) else False})

    def _fail(self, kind, message, transient=False, final=False):
        now = fields.Datetime.now()
        config = self.env['shopify.config']
        if transient:
            count = self.transient_count + 1
            vals = {'transient_count': count, 'error_kind': kind, 'message': message}
            if count >= config.get('max_transient'):
                vals['state'] = 'attention'
            else:
                vals.update(state='pending', next_try=now + timedelta(minutes=min(count, 10)))
            self.write(vals)
            _logger.warning('Shopify job %s: %s (will retry): %s', self.id, kind, message)
            if vals.get('state') == 'attention':
                self._warn_responsible()
            return
        attempts = self.attempts + 1
        vals = {'attempts': attempts, 'error_kind': kind, 'message': message}
        backoff = config.backoff()
        if final or attempts >= config.get('max_attempts'):
            vals['state'] = 'attention'
        else:
            vals.update(state='pending', next_try=now + timedelta(minutes=backoff[min(attempts, len(backoff)) - 1]))
        self.write(vals)
        _logger.info('Shopify job %s: %s: %s', self.id, kind, message)
        if vals.get('state') == 'attention':
            self._warn_responsible()

    def _warn_responsible(self):
        """One open to-do per store for its responsible person, not one per failed job."""
        store = self.store_id.sudo()
        user = store.responsible_user_id
        if not (user and store.notify_on_attention):
            return
        summary = _('Shopify: orders or products need attention')
        if store.activity_ids.filtered(lambda a: a.summary == summary and a.user_id == user):
            return
        store.activity_schedule(
            'mail.mail_activity_data_todo', user_id=user.id, summary=summary,
            note=_('Open Shopify > Queue > Needs attention. Each job shows the reason and the fix.'))

    @api.model
    def _cron_process(self):
        """Worker: release stuck jobs, then run due jobs until the time budget is used."""
        now = fields.Datetime.now()
        config = self.env['shopify.config']
        stuck_after = timedelta(minutes=config.get('stuck_minutes'))
        budget = config.get('time_budget')
        stuck = self.search([('state', '=', 'running'), ('started_at', '<', now - stuck_after)])
        if stuck:
            # a worker that died is not the job's fault: no attempt is counted
            stuck.write({'state': 'pending', 'next_try': now})
        started = time.monotonic()
        in_cron = bool(self.env.context.get('ir_cron_progress_id'))
        while True:
            due = self.search([('state', '=', 'pending'), ('next_try', '<=', fields.Datetime.now())], limit=20)
            if not due:
                break
            for job in due:
                job._run_one()
                if in_cron:
                    self.env['ir.cron']._commit_progress(1)
                if time.monotonic() - started > budget:
                    self._trigger_worker()
                    return
            if not in_cron:
                # called by hand: one batch is enough
                break

    @api.model
    def _cron_cleanup(self):
        config = self.env['shopify.config']
        limit = fields.Datetime.now() - timedelta(days=config.get('job_retention_days'))
        self.search([('state', 'in', ('done', 'cancel')), ('done_at', '<', limit)]).unlink()
        self.env['shopify.webhook.delivery']._cron_cleanup()
        log_limit = fields.Datetime.now() - timedelta(days=config.get('log_retention_days'))
        self.env['shopify.api.log'].search([('create_date', '<', log_limit)]).unlink()

    # ------------------------------------------------------------------ buttons
    def action_retry(self):
        jobs = self.filtered(lambda j: j.state in ('attention', 'pending', 'cancel'))
        jobs.write({'state': 'pending', 'next_try': fields.Datetime.now(), 'attempts': 0, 'transient_count': 0})
        jobs.run()
        return True

    def action_ignore(self):
        self.filtered(lambda j: j.state != 'done').write({'state': 'cancel', 'done_at': fields.Datetime.now()})
        return True

    def action_mark_done(self):
        self.write({'state': 'done', 'done_at': fields.Datetime.now()})
        return True

    def action_open_record(self):
        self.ensure_one()
        if not (self.res_model and self.res_id):
            raise UserError(_('This job has no Odoo record yet.'))
        return {'type': 'ir.actions.act_window', 'res_model': self.res_model, 'res_id': self.res_id,
                'view_mode': 'form', 'target': 'current'}


class ShopifyWebhookDelivery(models.Model):
    """Webhook deliveries already received, to drop the copies Shopify sends on retries."""
    _name = 'shopify.webhook.delivery'
    _description = 'Shopify Webhook Delivery'
    _order = 'id desc'

    store_id = fields.Many2one('shopify.store', required=True, ondelete='cascade', index=True)
    company_id = fields.Many2one(related='store_id.company_id', store=True)
    webhook_id = fields.Char(required=True, index=True)
    topic = fields.Char()

    _store_webhook_unique = models.Constraint('unique(store_id, webhook_id)', 'Delivery already received.')

    @api.model
    def _cron_cleanup(self):
        self.search([('create_date', '<', fields.Datetime.now() - timedelta(days=7))]).unlink()
