import json
import logging
import time
from datetime import timedelta

import psycopg2.errors

from markupsafe import Markup

from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError

from .qbo_extra import tracked
from ..lib.client import QboError

_logger = logging.getLogger(__name__)

TRANSIENT_KINDS = {'timeout', 'network', 'rate_limit', 'server'}

PROBLEMS = [
    ('not_mapped', 'Not mapped'), ('total_mismatch', 'Totals differ'), ('closed_period', 'Books closed'),
    ('duplicate_name', 'Name already used'), ('duplicate_number', 'Number already used'),
    ('conflict', 'Changed on both sides'), ('stale', 'Changed at the same time'), ('inactive', 'Inactive in QuickBooks'),
    ('invalid_ref', 'Unknown reference'), ('missing', 'Value missing'), ('too_long', 'Text too long'),
    ('plan', 'Not in the QuickBooks plan'), ('usage_limit', 'QuickBooks plan limit'),
    ('company_status', 'QuickBooks subscription'), ('partner_missing', 'Contact missing'),
    ('product_missing', 'Product missing'), ('linked_missing', 'Linked document missing'),
    ('auth', 'Access refused'), ('config', 'Settings'), ('not_found', 'Not in QuickBooks'),
    ('rejected', 'Refused by QuickBooks'), ('held', 'Held for review'), ('timeout', 'Timeout'),
    ('network', 'Network'), ('rate_limit', 'Too many calls'), ('server', 'QuickBooks unavailable'),
    ('unexpected', 'Unexpected error'),
]

FIX_HINTS = {
    'not_mapped': 'Open QuickBooks > Mapping and link the account, tax or journal named in the message, then press '
                  'Retry. Auto map fills most of them by number and name.',
    'total_mismatch': 'QuickBooks worked out another total. Compare the taxes and roundings of both documents, check '
                      'the tax mapping or the allowed difference on the QuickBooks company, then Retry.',
    'closed_period': 'The books are closed in QuickBooks for this date. Reopen the period in QuickBooks or choose '
                     '"Date it on the first open day" on the QuickBooks company, then Retry.',
    'duplicate_name': 'QuickBooks already has a customer, vendor or employee with this name. Link the existing one '
                      'from the contact (QuickBooks tab) or set a suffix on the QuickBooks company, then Retry.',
    'duplicate_number': 'QuickBooks already has a document with this number. Choose another rule for used numbers '
                        'on the QuickBooks company, or switch off custom numbers in QuickBooks, then Retry.',
    'conflict': 'The record changed in Odoo and in QuickBooks. Compare both, then press "Keep Odoo" or "Keep '
                'QuickBooks" on the job.',
    'stale': 'Someone changed the record in QuickBooks at the same moment. Press Retry; it is read again first.',
    'inactive': 'The customer, vendor, item or account used is inactive or was deleted in QuickBooks. Make it active '
                'again there, or link another one in Odoo, then Retry.',
    'invalid_ref': 'A reference sent does not exist in QuickBooks (often a mapped account or tax that was removed). '
                   'Read the lists again (QuickBooks company > Read lists), fix the mapping, then Retry.',
    'missing': 'QuickBooks needs a value that is empty in Odoo. The message names the field.',
    'too_long': 'A text is longer than QuickBooks allows. Shorten it in Odoo, then Retry.',
    'plan': 'The QuickBooks plan does not include this feature (for example classes, locations, inventory or '
            'multicurrency). Switch it on or upgrade in QuickBooks, or change the option in Odoo.',
    'usage_limit': 'The QuickBooks plan limit is reached (250 accounts, or 40 classes and locations on Plus). Make '
                   'unused ones inactive in QuickBooks or upgrade the plan.',
    'company_status': 'The QuickBooks subscription is not active. Sort it out with Intuit, then Retry.',
    'partner_missing': 'The contact could not be found or made. Link it from the contact (QuickBooks tab), or switch '
                       'on "Create contacts that are missing", then Retry.',
    'product_missing': 'The item could not be found or made. Link it from the product, or switch on "Create products '
                       'that are missing", then Retry.',
    'linked_missing': 'The invoice or bill this payment belongs to is not in QuickBooks yet. Send it first; the '
                      'payment follows on its own.',
    'auth': 'Intuit refused the access: the connection expired or was disconnected. Press Connect on the QuickBooks '
            'company.',
    'config': 'Check Settings > QuickBooks: the Intuit app keys and the options named in the message.',
    'not_found': 'The record no longer exists in QuickBooks.',
    'rejected': 'QuickBooks refused the data. Read the message, correct the record in Odoo and press Retry.',
    'held': 'This needs a person to look at it. Read the message, then mark the job done.',
    'unexpected': 'An error in Odoo stopped the job. Read the message; if it repeats, send it to support.',
    'timeout': 'QuickBooks was slow. The job is retried on its own.',
    'rate_limit': 'QuickBooks asked to slow down. The job is retried on its own.',
    'network': 'QuickBooks could not be reached. The job is retried on its own.',
    'server': 'QuickBooks answered with a server error. The job is retried on its own.',
}

KINDS = [
    ('customer', 'Send customer'), ('vendor', 'Send vendor'), ('item', 'Send product'),
    ('invoice', 'Send invoice or credit note'), ('bill', 'Send bill or refund'), ('payment', 'Send customer payment'),
    ('bill_payment', 'Send vendor payment'), ('credit_apply', 'Send applied credit'), ('entry', 'Send journal entry'),
    ('entry_summary', 'Send journal summary'), ('estimate', 'Send estimate'), ('purchase_order', 'Send purchase order'),
    ('stock', 'Send stock change'), ('cancel', 'Void or delete in QuickBooks'), ('pull', 'Read from QuickBooks'),
]


class LogBuffer:
    """Call log lines of one job, kept outside the job's savepoint."""

    def __init__(self):
        self.lines = []


class NeedsAttention(str):
    """A job result that worked but still needs a person."""

    def __new__(cls, text, kind):
        obj = super().__new__(cls, text)
        obj.kind = kind
        return obj


class JobError(Exception):
    """A business problem that retrying alone does not solve."""

    def __init__(self, message, kind='unexpected', retry=False, then=None):
        super().__init__(message)
        self.kind = kind
        self.retry = retry
        # jobs to queue after the failed one is rolled back: [(kind, record)]
        self.then = then or []


class QboJob(models.Model):
    _name = 'qbo.job'
    _description = 'QuickBooks Job'
    _order = 'priority desc, id'
    _rec_name = 'display_label'

    connection_id = fields.Many2one('qbo.connection', 'QuickBooks company', required=True, ondelete='cascade',
                                    index=True,
                                    help='The QuickBooks company this record belongs to.')
    company_id = fields.Many2one(related='connection_id.company_id', store=True)
    kind = fields.Selection(KINDS, 'Type', required=True, index=True,
                            help='What the job does: send an invoice, read a payment, read the lists...')
    direction = fields.Selection([('out', 'To QuickBooks'), ('in', 'From QuickBooks')], compute='_compute_direction',
                                 store=True,
                                 help='From Odoo to QuickBooks, or from QuickBooks to Odoo.')
    qbo_type = fields.Char('QuickBooks type', index=True, help='QuickBooks entity the job works on.')
    qbo_id = fields.Char('QuickBooks ID', index=True, help='ID of the QuickBooks record.')
    operation = fields.Char(help='What QuickBooks said happened: created, updated, deleted, void, merged.')
    res_model = fields.Char('Odoo model', index=True, help='Model of the Odoo record.')
    res_id = fields.Many2oneReference('Odoo record', model_field='res_model', index=True,
                                      help='The Odoo record the job works on.')
    display_label = fields.Char(compute='_compute_label', help='Short description shown in lists.')
    reference = fields.Char(help='Number or name, when known')
    payload = fields.Text(help='Data the job works on, for example the webhook body.')
    topic = fields.Char('Source', help='What made the job: webhook, change check, schedule or button')
    priority = fields.Integer(default=0, help='Jobs with a lower number run first.')
    state = fields.Selection([('pending', 'Waiting'), ('running', 'Running'), ('done', 'Done'),
                              ('attention', 'Needs attention'), ('cancel', 'Ignored')], 'Status', default='pending',
                             required=True, index=True,
                             help='Waiting, running, done, needs attention, ignored or cancelled.')
    attempts = fields.Integer(readonly=True, help='Times the job failed so far.')
    transient_count = fields.Integer('Temporary failures', readonly=True,
                                     help='Timeouts and busy answers so far; they do not count as failures until the '
                                          'limit.')
    next_try = fields.Datetime('Next try', default=fields.Datetime.now, index=True,
                               help='The job is not run again before this time.')
    started_at = fields.Datetime('Started on', readonly=True, help='When the job last started.')
    done_at = fields.Datetime('Done on', readonly=True, help='When the job finished.')
    error_kind = fields.Selection(PROBLEMS, 'Problem', index=True,
                                  help='Kind of problem, to tell what to fix: not mapped, closed books, refused by '
                                       'QuickBooks...')
    error_code = fields.Char('QuickBooks code', readonly=True, help='Error code QuickBooks gave.')
    intuit_tid = fields.Char('Intuit request ID', readonly=True,
                             help='Give it to Intuit support when they ask about a call.')
    message = fields.Text(help='Error of the last failed run.')
    fix_hint = fields.Text(compute='_compute_fix_hint', help='What to do about this kind of problem.')
    note = fields.Text('Result', help='What the job did.')
    ignore_reason = fields.Text('Why it was ignored', readonly=True, help='Why someone marked the job as ignored.')

    @api.depends('kind')
    def _compute_direction(self):
        for job in self:
            job.direction = 'in' if job.kind == 'pull' else 'out'

    def _compute_label(self):
        labels = dict(self._fields['kind'].selection)
        for job in self:
            label = labels.get(job.kind, job.kind)
            if job.kind == 'pull':
                label = _('Read %(type)s', type=job.qbo_type or '')
            job.display_label = f"{label} {job.reference or job.qbo_id or ''}".strip()

    @api.depends('error_kind')
    def _compute_fix_hint(self):
        for job in self:
            job.fix_hint = FIX_HINTS.get(job.error_kind or '', '')

    # ------------------------------------------------------------------ queueing
    @api.model
    def enqueue(self, connection, kind, record=None, qbo_type=None, qbo_id=None, payload=None, reference=None,
                topic=None, priority=0, delay=0, operation=None):
        """Make a job, or bring forward the open job of the same record."""
        payload_text = json.dumps(payload) if payload is not None and not isinstance(payload, str) else payload
        when = fields.Datetime.now() + timedelta(minutes=delay or 0)
        domain = [('connection_id', '=', connection.id), ('kind', '=', kind), ('state', 'in', ('pending', 'attention'))]
        if record is not None:
            domain += [('res_model', '=', record._name), ('res_id', '=', record.id)]
        else:
            domain += [('qbo_type', '=', qbo_type), ('qbo_id', '=', str(qbo_id))]
        open_job = self.search(domain, limit=1)
        if open_job:
            vals = {'next_try': when, 'state': 'pending', 'priority': max(priority, open_job.priority)}
            for key, value in (('payload', payload_text), ('reference', reference), ('topic', topic),
                               ('operation', operation)):
                if value is not None:
                    vals[key] = value
            open_job.write(vals)
            return open_job
        vals = {'connection_id': connection.id, 'kind': kind, 'payload': payload_text, 'reference': reference,
                'topic': topic, 'priority': priority, 'next_try': when, 'operation': operation,
                'qbo_type': qbo_type, 'qbo_id': str(qbo_id) if qbo_id else False}
        if record is not None:
            vals.update(res_model=record._name, res_id=record.id,
                        reference=reference or (record.display_name or '')[:200])
        return self.create(vals)

    @api.model
    def _trigger_worker(self):
        cron = self.env.ref('prisma_quickbooks_connector.cron_process_jobs', raise_if_not_found=False)
        if cron and cron.sudo().active:
            cron.sudo()._trigger()

    def payload_data(self):
        self.ensure_one()
        try:
            return json.loads(self.payload) if self.payload else None
        except ValueError:
            return None

    def record(self):
        self.ensure_one()
        if not (self.res_model and self.res_id):
            return None
        return self.env[self.res_model].browse(self.res_id).exists()

    def link_record(self, record):
        self.ensure_one()
        self.write({'res_model': record._name, 'res_id': record.id})

    # ------------------------------------------------------------------ running
    def _handler(self):
        out = self.env['qbo.export']
        return {
            'customer': out._job_partner, 'vendor': out._job_partner, 'item': out._job_item,
            'invoice': out._job_move, 'bill': out._job_move, 'payment': out._job_payment,
            'bill_payment': out._job_payment, 'credit_apply': out._job_credit_apply, 'entry': out._job_entry,
            'entry_summary': out._job_entry_summary, 'estimate': out._job_order, 'purchase_order': out._job_order,
            'stock': out._job_stock, 'cancel': out._job_cancel, 'pull': self.env['qbo.import']._job_pull,
        }[self.kind]

    def run(self):
        """Process the given jobs now, each in its own savepoint. Returns how many are done."""
        done = 0
        for job in self:
            if job.state not in ('pending', 'attention', 'running'):
                continue
            job._run_one()
            done += job.state == 'done'
        return done

    def _run_one(self):
        self.ensure_one()
        self.env.cr.execute('SELECT id FROM qbo_job WHERE id = %s FOR UPDATE SKIP LOCKED', [self.id])
        if not self.env.cr.fetchone():
            return
        self.write({'state': 'running', 'started_at': fields.Datetime.now()})
        buffer = LogBuffer()
        job = self.sudo().with_company(self.connection_id.company_id).with_context(qbo_log_buffer=buffer,
                                                                                   qbo_syncing=True)
        note = None
        failed = True
        try:
            with self.env.cr.savepoint():
                note = job._handler()(job)
                self.env.flush_all()
            failed = False
        except (psycopg2.errors.SerializationFailure, psycopg2.errors.DeadlockDetected,
                psycopg2.errors.LockNotAvailable):
            raise
        except QboError as exc:
            self._fail(exc.kind, str(exc), transient=exc.retryable or exc.kind in TRANSIENT_KINDS, code=exc.code,
                       tid=exc.tid, final=exc.kind in ('auth', 'plan', 'company_status', 'usage_limit'))
            if exc.kind == 'auth':
                self.connection_id._warn(_('QuickBooks connection must be renewed'),
                                         _('Intuit refused the access. Press Connect on the QuickBooks company.'))
        except JobError as exc:
            self._fail(exc.kind, str(exc), final=not exc.retry)
            for kind, record in exc.then:
                self.enqueue(self.connection_id, kind, record.browse(record.id), topic=self.display_label,
                             priority=self.priority + 1)
        except (UserError, ValidationError) as exc:
            self._fail('rejected' if self.direction == 'out' else 'unexpected', str(exc), final=True)
        except Exception as exc:  # keep the queue alive, the error is logged with its trace
            _logger.exception('QuickBooks job %s failed', self.id)
            self._fail('unexpected', f'{type(exc).__name__}: {exc}')
        finally:
            if buffer.lines:
                self.env['qbo.api.log'].sudo().create(buffer.lines)
        if failed:
            return
        if isinstance(note, NeedsAttention):
            self.write({'state': 'attention', 'error_kind': note.kind, 'message': str(note), 'note': str(note)})
            self._warn_responsible()
            return
        self.write({'state': 'done', 'done_at': fields.Datetime.now(), 'error_kind': False, 'message': False,
                    'error_code': False, 'note': note if isinstance(note, str) else False})

    def _fail(self, kind, message, transient=False, final=False, code=None, tid=None):
        now = fields.Datetime.now()
        config = self.env['qbo.config']
        if kind not in dict(PROBLEMS):
            kind = 'rejected' if kind in ('duplicate_request', 'link') else 'unexpected'
        base = {'error_kind': kind, 'message': message, 'error_code': code or False, 'intuit_tid': tid or False}
        if transient:
            count = self.transient_count + 1
            vals = dict(base, transient_count=count)
            if count >= config.get('max_transient'):
                vals['state'] = 'attention'
            else:
                vals.update(state='pending', next_try=now + timedelta(minutes=min(count, 10)))
            self.write(vals)
            _logger.warning('QuickBooks job %s: %s (retried): %s', self.id, kind, message)
        else:
            attempts = self.attempts + 1
            vals = dict(base, attempts=attempts)
            backoff = config.backoff()
            if final or attempts >= config.get('max_attempts'):
                vals['state'] = 'attention'
            else:
                vals.update(state='pending',
                            next_try=now + timedelta(minutes=backoff[min(attempts, len(backoff)) - 1]))
            self.write(vals)
            _logger.info('QuickBooks job %s: %s: %s', self.id, kind, message)
        if vals.get('state') == 'attention':
            self._warn_responsible()
        self._mark_record()

    def _mark_record(self):
        """Show the problem on the Odoo document too."""
        record = self.record()
        if record is not None and record and 'qbo_state' in record._fields:
            record.sudo().with_context(qbo_syncing=True).write({'qbo_state': 'error', 'qbo_error': self.message})

    def _warn_responsible(self):
        self.connection_id._warn(_('QuickBooks: records need attention'),
                                 _('Open QuickBooks > Queue > Needs attention. Each job shows the reason and the fix.'))
        self.connection_id._alert('problem', _('QuickBooks: %s needs attention', self.display_label or self.reference
                                               or self.kind),
                                  Markup('%s<br/>%s') % (self.message or '', self.fix_hint or ''))

    @api.model
    @tracked('queue')
    def _cron_process(self):
        """Worker: free jobs left running by a dead worker, then run due jobs within a time budget."""
        now = fields.Datetime.now()
        config = self.env['qbo.config']
        stuck = self.search([('state', '=', 'running'),
                             ('started_at', '<', now - timedelta(minutes=config.get('stuck_minutes')))])
        if stuck:
            stuck.write({'state': 'pending', 'next_try': now})
        budget = config.get('time_budget')
        started = time.monotonic()
        in_cron = bool(self.env.context.get('ir_cron_progress_id'))
        paused = self.env['qbo.connection'].search([('state', '=', 'connected')])._update_pause()
        # a paused company still reads from QuickBooks and runs what someone asked for with a button
        hold = ['|', '|', ('connection_id', 'not in', paused.ids), ('kind', '=', 'pull'), ('topic', '=', 'button')] \
            if paused else []
        while True:
            due = self.search([('state', '=', 'pending'), ('next_try', '<=', fields.Datetime.now()),
                               ('connection_id.state', '=', 'connected')] + hold, limit=20)
            if not due:
                break
            for job in due:
                job._run_one()
                if in_cron:
                    self.env['ir.cron']._commit_progress(1)
                if time.monotonic() - started > budget:
                    self._trigger_worker()
                    return 'paused' if paused else None
            if not in_cron:
                break
        return 'paused' if paused else None

    @api.model
    def _cron_cleanup(self):
        config = self.env['qbo.config']
        limit = fields.Datetime.now() - timedelta(days=config.get('job_retention_days'))
        self.search([('state', 'in', ('done', 'cancel')), ('done_at', '<', limit)]).unlink()
        self.env['qbo.webhook.event'].search(
            [('create_date', '<', fields.Datetime.now() - timedelta(days=7))]).unlink()
        log_limit = fields.Datetime.now() - timedelta(days=config.get('log_retention_days'))
        self.env['qbo.api.log'].search([('create_date', '<', log_limit)]).unlink()

    # ------------------------------------------------------------------ buttons
    def action_retry(self):
        jobs = self.filtered(lambda j: j.state in ('attention', 'pending', 'cancel'))
        jobs.write({'state': 'pending', 'next_try': fields.Datetime.now(), 'attempts': 0, 'transient_count': 0})
        jobs.run()
        return True

    def action_keep_odoo(self):
        """Conflict: send the Odoo version over the QuickBooks one."""
        jobs = self.filtered(lambda j: j.state == 'attention')
        for job in jobs:
            job.with_context(qbo_force_out=True).write({'state': 'pending', 'attempts': 0})
            job.with_context(qbo_force_out=True).run()
        return True

    def action_keep_qbo(self):
        """Conflict: read the QuickBooks version over the Odoo one."""
        for job in self.filtered(lambda j: j.state == 'attention' and j.res_model and j.res_id):
            binding = self.env['qbo.binding'].search([('connection_id', '=', job.connection_id.id),
                                                      ('res_model', '=', job.res_model),
                                                      ('res_id', '=', job.res_id)], limit=1)
            if binding:
                pull = self.enqueue(job.connection_id, 'pull', qbo_type=binding.qbo_type, qbo_id=binding.qbo_id,
                                    topic='button', payload={'force_in': True})
                pull.run()
            job.write({'state': 'done', 'done_at': fields.Datetime.now(), 'note': _('QuickBooks version kept.')})
        return True

    def action_ignore(self, reason=None):
        vals = {'state': 'cancel', 'done_at': fields.Datetime.now()}
        if reason:
            vals['ignore_reason'] = reason
        self.filtered(lambda j: j.state != 'done').write(vals)
        return True

    def action_ignore_with_reason(self):
        return {'type': 'ir.actions.act_window', 'res_model': 'qbo.ignore.wizard', 'view_mode': 'form',
                'target': 'new', 'name': _('Ignore'),
                'context': {'active_model': 'qbo.job', 'active_ids': self.ids}}

    def action_mark_done(self):
        self.write({'state': 'done', 'done_at': fields.Datetime.now()})
        return True

    def action_open_record(self):
        self.ensure_one()
        if not (self.res_model and self.res_id):
            raise UserError(_('This job has no Odoo record yet.'))
        return {'type': 'ir.actions.act_window', 'res_model': self.res_model, 'res_id': self.res_id,
                'view_mode': 'form', 'target': 'current'}


class QboWebhookEvent(models.Model):
    """Events already received, to drop the copies Intuit sends when it retries."""
    _name = 'qbo.webhook.event'
    _description = 'QuickBooks Webhook Event'
    _order = 'id desc'

    connection_id = fields.Many2one('qbo.connection', required=True, ondelete='cascade', index=True,
                                    help='The QuickBooks company this record belongs to.')
    event_id = fields.Char(required=True, index=True, help='ID of the webhook event; one received twice is ignored.')
    entity = fields.Char(help='QuickBooks entity that changed.')
    operation = fields.Char(help='Create, update, delete, void, merge or emailed.')

    _event_unique = models.Constraint('unique(connection_id, event_id)', 'Event already received.')


class QboApiLog(models.Model):
    _name = 'qbo.api.log'
    _description = 'QuickBooks Call Log'
    _order = 'id desc'

    connection_id = fields.Many2one('qbo.connection', 'QuickBooks company', required=True, ondelete='cascade',
                                    index=True,
                                    help='The QuickBooks company this record belongs to.')
    method = fields.Char(help='HTTP method of the call.')
    path = fields.Char(help='API address called.')
    duration_ms = fields.Integer('Time (ms)', help='How long QuickBooks took to answer.')
    status_code = fields.Integer('HTTP status', help='HTTP status of the answer.')
    is_read = fields.Boolean('Read call', help='Intuit counts read calls against the monthly allowance.')
    full = fields.Boolean('Kept in full', help='The request and answer are kept in full, not only their size.')
    error = fields.Char(help='Error QuickBooks gave, if any.')
    request_body = fields.Text('Sent', help='What was sent.')
    response_body = fields.Text('Answer', help='What QuickBooks answered.')
