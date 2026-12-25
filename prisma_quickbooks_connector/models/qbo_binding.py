import hashlib
import json

from odoo import _, api, fields, models


class QboBinding(models.Model):
    """The link between one Odoo record and one QuickBooks record."""
    _name = 'qbo.binding'
    _description = 'QuickBooks Link'
    _order = 'id desc'
    _rec_name = 'qbo_name'

    connection_id = fields.Many2one('qbo.connection', 'QuickBooks company', required=True, ondelete='cascade',
                                    index=True,
                                    help='The QuickBooks company this record belongs to.')
    company_id = fields.Many2one(related='connection_id.company_id', store=True)
    res_model = fields.Char('Odoo model', required=True, index=True, help='Model of the Odoo record.')
    res_id = fields.Many2oneReference('Odoo record', model_field='res_model', required=True, index=True,
                                      help='The Odoo record linked.')
    record_name = fields.Char('Odoo record name', compute='_compute_record_name',
                              help='Name of the Odoo record, kept for lists.')
    qbo_type = fields.Char('QuickBooks type', required=True, index=True,
                           help='QuickBooks entity, for example Invoice or Customer.USD.')
    qbo_id = fields.Char('QuickBooks ID', required=True, index=True, help='ID of the record in QuickBooks.')
    qbo_name = fields.Char('QuickBooks name or number', help='Name or document number in QuickBooks.')
    sync_token = fields.Char(help='Version number QuickBooks needs to accept an update.')
    origin = fields.Selection([('odoo', 'Made in Odoo'), ('qbo', 'Made in QuickBooks')], default='odoo',
                              help='Made by Odoo, or found in QuickBooks and linked.')
    sent_hash = fields.Char(help='Fingerprint of what was last sent, to skip sends that change nothing.')
    qbo_updated = fields.Char('Changed in QuickBooks at', help='QuickBooks LastUpdatedTime when last read or sent.')
    last_sync = fields.Datetime(default=fields.Datetime.now, help='When the record was last sent or read.')
    qbo_total = fields.Float('QuickBooks total', digits=(16, 2), help='Total of the document in QuickBooks.')
    qbo_balance = fields.Float('QuickBooks open balance', digits=(16, 2), help='Amount still open in QuickBooks.')
    pay_link = fields.Char('QuickBooks payment link', help='Link where the customer can pay online.')
    voided = fields.Boolean('Voided or deleted in QuickBooks', help='The document was voided or deleted in QuickBooks.')

    _record_unique = models.Constraint('unique(connection_id, res_model, res_id, qbo_type)',
                                       'This Odoo record is already linked for this QuickBooks type.')
    _qbo_unique = models.Constraint('unique(connection_id, qbo_type, qbo_id, res_model)',
                                    'This QuickBooks record is already linked.')

    def _compute_record_name(self):
        for rec in self:
            record = self.env[rec.res_model].browse(rec.res_id).exists() if rec.res_model in self.env else None
            rec.record_name = record.display_name if record else _('(removed)')

    @api.model
    def lookup(self, connection, record, qbo_type=None):
        domain = [('connection_id', '=', connection.id), ('res_model', '=', record._name), ('res_id', '=', record.id)]
        if qbo_type:
            domain.append(('qbo_type', '=', qbo_type))
        return self.search(domain, limit=1)

    @api.model
    def lookup_qbo(self, connection, qbo_type, qbo_id, res_model=None):
        domain = [('connection_id', '=', connection.id), ('qbo_type', '=', qbo_type), ('qbo_id', '=', str(qbo_id))]
        if res_model:
            domain.append(('res_model', '=', res_model))
        return self.search(domain, limit=1)

    @api.model
    def record_of(self, connection, qbo_type, qbo_id, res_model):
        binding = self.lookup_qbo(connection, qbo_type, qbo_id, res_model)
        if not binding:
            return self.env[res_model]
        return self.env[res_model].browse(binding.res_id).exists()

    @api.model
    def link(self, connection, record, qbo_type, data, origin=None, sent=None):
        """Create or refresh the link from a QuickBooks answer."""
        meta = data.get('MetaData') or {}
        vals = {'qbo_id': str(data.get('Id')), 'sync_token': str(data.get('SyncToken') or '0'),
                'qbo_name': data.get('DisplayName') or data.get('Name') or data.get('DocNumber') or
                str(data.get('Id')), 'qbo_updated': meta.get('LastUpdatedTime') or False,
                'last_sync': fields.Datetime.now(), 'voided': False}
        if 'TotalAmt' in data:
            vals['qbo_total'] = float(data.get('TotalAmt') or 0.0)
        if 'Balance' in data:
            vals['qbo_balance'] = float(data.get('Balance') or 0.0)
        if data.get('InvoiceLink'):
            vals['pay_link'] = data['InvoiceLink']
        if sent is not None:
            vals['sent_hash'] = fingerprint(sent)
        if 'qbo_state' in record._fields and record.qbo_state in ('none', 'queued', False):
            record.with_context(qbo_syncing=True).write({'qbo_state': 'sent', 'qbo_error': False})
        binding = self.lookup(connection, record, qbo_type)
        if binding:
            binding.write(vals)
            return binding
        other = self.lookup_qbo(connection, qbo_type, data.get('Id'), record._name)
        if other:
            other.write(dict(vals, res_id=record.id))
            return other
        vals.update(connection_id=connection.id, res_model=record._name, res_id=record.id, qbo_type=qbo_type,
                    origin=origin or 'odoo')
        return self.create(vals)

    def action_open_record(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_window', 'res_model': self.res_model, 'res_id': self.res_id,
                'view_mode': 'form', 'target': 'current'}

    def action_read_again(self):
        for rec in self:
            job = self.env['qbo.job'].enqueue(rec.connection_id, 'pull', qbo_type=rec.qbo_type, qbo_id=rec.qbo_id,
                                              topic='button', payload={'force_in': True})
            job.run()
        return True


def fingerprint(payload):
    clean = {k: v for k, v in (payload or {}).items() if k not in ('SyncToken', 'sparse', 'Id')}
    return hashlib.sha1(json.dumps(clean, sort_keys=True, default=str).encode()).hexdigest()
