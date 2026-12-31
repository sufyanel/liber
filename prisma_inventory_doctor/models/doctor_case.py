"""Diagnoses: one line per root cause, with the findings it explains.

The same problem shows up on many records (ten deliveries waiting for the
same product, four drafts past their date). A diagnosis groups them, adds
up what they share and links symptoms to the product level cause that
explains them, so the list reads like a doctor's report instead of a log.
"""
from datetime import timedelta

from odoo import api, fields, models
from odoo.exceptions import AccessError

RANK = {'blocker': 0, 'warning': 1, 'info': 2}
# Product level checks that explain the availability problems of the same product.
ROOT_CHECKS = ('replenish_failed', 'no_supply', 'order_waiting', 'shortage')
EXPLAINED_CHECKS = ('not_enough_stock', 'mo_components', 'repair_parts', 'shortage', 'waiting_other',
                    'order_waiting')
# Findings grouped per product; the rest per record or per check.
PER_PRODUCT_SCOPES = ('transfer', 'order', 'product', 'stock', 'lot', 'valuation')


class PrismaDoctorCase(models.Model):
    _name = 'prisma.doctor.case'
    _description = 'Inventory Doctor diagnosis'
    _order = 'severity_rank, is_root desc, finding_count desc, id'

    name = fields.Char('Diagnosis', required=True, readonly=True)
    check_id = fields.Many2one('prisma.doctor.check', required=True, readonly=True, ondelete='cascade', index=True)
    scope = fields.Selection(related='check_id.scope', store=True, string='Area')
    severity = fields.Selection([
        ('blocker', 'Blocks work'),
        ('warning', 'Needs attention'),
        ('info', 'Good to know'),
    ], readonly=True, required=True, default='warning')
    severity_rank = fields.Integer(readonly=True)
    key = fields.Char(required=True, readonly=True, index=True)
    company_id = fields.Many2one('res.company', required=True, readonly=True, index=True)
    product_id = fields.Many2one('product.product', readonly=True, index=True)
    res_model = fields.Char(readonly=True)
    res_id = fields.Integer(readonly=True)
    record_name = fields.Char('Record', readonly=True)
    state = fields.Selection([('open', 'Open'), ('solved', 'Solved')], default='open', readonly=True, index=True)
    finding_ids = fields.One2many('prisma.doctor.finding', 'case_id', readonly=True)
    finding_count = fields.Integer('Seen on', readonly=True, help="Number of transfers, orders or records concerned.")
    picking_count = fields.Integer('Transfers', readonly=True)
    summary = fields.Text(readonly=True)
    cause = fields.Text('Why', readonly=True)
    impact = fields.Text('What happens', readonly=True)
    action_text = fields.Text('What to do', readonly=True)
    records_text = fields.Text('Where', readonly=True)
    first_seen = fields.Datetime(readonly=True)
    last_seen = fields.Datetime(readonly=True)
    solved_on = fields.Datetime(readonly=True)
    is_root = fields.Boolean('Root cause', readonly=True,
                             help="Explains other diagnoses of the same product.")
    root_case_id = fields.Many2one('prisma.doctor.case', 'Explained by', readonly=True, ondelete='set null')
    child_case_ids = fields.One2many('prisma.doctor.case', 'root_case_id', 'Also explains', readonly=True)
    child_count = fields.Integer('Explains', readonly=True, help='Number of other diagnoses this one explains.')

    _key_unique = models.Constraint('unique(key, company_id)', 'One diagnosis per root cause and company.')

    # ------------------------------------------------------------------
    # Actions
    # ------------------------------------------------------------------
    def action_open_findings(self):
        self.ensure_one()
        action = self.env['ir.actions.act_window']._for_xml_id('prisma_inventory_doctor.action_doctor_finding')
        action.update(domain=[('case_id', '=', self.id)], context={'search_default_open': 1},
                      name=self.name)
        return action

    def action_open_pickings(self):
        self.ensure_one()
        pickings = self.finding_ids.filtered(lambda f: f.state == 'open').picking_id
        return {'type': 'ir.actions.act_window', 'res_model': 'stock.picking', 'name': self.name,
                'view_mode': 'list,form', 'domain': [('id', 'in', pickings.ids)]}

    def action_open_record(self):
        self.ensure_one()
        if self.res_model and self.res_id and self.res_model in self.env:
            return {'type': 'ir.actions.act_window', 'res_model': self.res_model, 'res_id': self.res_id,
                    'view_mode': 'form', 'views': [(False, 'form')]}
        if self.product_id:
            return {'type': 'ir.actions.act_window', 'res_model': 'product.template',
                    'res_id': self.product_id.product_tmpl_id.id, 'view_mode': 'form', 'views': [(False, 'form')]}
        return False

    def action_ignore(self):
        self.finding_ids.filtered(lambda f: f.state == 'open').action_ignore()
        self.env['prisma.doctor.case']._rebuild(self.company_id)
        return True

    # ------------------------------------------------------------------
    # Building
    # ------------------------------------------------------------------
    @api.model
    def _case_key(self, finding):
        check = finding.check_id
        if finding.product_id and finding.scope in PER_PRODUCT_SCOPES:
            return 'p:%s:%s' % (check.id, finding.product_id.id), 'product'
        if finding.res_model and finding.scope in ('setup', 'valuation'):
            return 'r:%s:%s:%s' % (check.id, finding.res_model, finding.res_id), 'record'
        return 'c:%s' % check.id, 'check'

    @api.model
    def _rebuild(self, companies=None):
        t = self.env._
        companies = companies or self.env['res.company'].search([])
        Finding = self.env['prisma.doctor.finding'].sudo()
        now = fields.Datetime.now()
        for company in companies:
            findings = Finding.search([('state', '=', 'open'), ('company_id', '=', company.id)])
            groups = {}
            for finding in findings:
                key, kind = self._case_key(finding)
                groups.setdefault(key, (kind, []))[1].append(finding)
            existing = {c.key: c for c in self.sudo().search([('company_id', '=', company.id)])}
            touched = self.sudo()
            for key, (kind, items) in groups.items():
                items.sort(key=lambda f: (RANK.get(f.severity, 3), f.id))
                lead = items[0]
                check = lead.check_id
                pickings = Finding.browse([f.id for f in items]).picking_id
                where = [f.picking_id.name or f.record_name or f.location_id.display_name or f.lot_id.name
                         or f.product_id.display_name for f in items]
                where = [w for w in dict.fromkeys(where) if w]
                if kind == 'product':
                    name = '%s: %s' % (check.name, lead.product_id.display_name)
                elif kind == 'record':
                    name = '%s: %s' % (check.name, lead.record_name)
                else:
                    name = check.name
                if len(items) == 1:
                    summary = lead.message
                    first_fact = (lead.facts or '').strip().splitlines()[:1]
                    if first_fact and len(lead.message) < 90 and first_fact[0] not in summary:
                        summary += '\n' + first_fact[0]
                elif pickings and len(pickings) == len(items):
                    names = pickings.mapped('name')
                    summary = t("On %(count)s transfers: %(list)s.", count=len(items), list=', '.join(names[:6])
                                + (t(" and %s more", len(names) - 6) if len(names) > 6 else ''))
                    if kind == 'product':
                        summary += ' ' + t("For example: %s", lead.message)
                else:
                    summary = t("On %(count)s records: %(list)s.", count=len(items), list=', '.join(where[:6])
                                + (t(" and %s more", len(where) - 6) if len(where) > 6 else ''))
                vals = {
                    'name': name,
                    'check_id': check.id,
                    'severity': lead.severity,
                    'severity_rank': RANK.get(lead.severity, 3),
                    'product_id': lead.product_id.id if kind == 'product' else False,
                    'res_model': lead.res_model if kind == 'record' else False,
                    'res_id': lead.res_id if kind == 'record' else False,
                    'record_name': lead.record_name if kind == 'record' else False,
                    'state': 'open',
                    'finding_count': len(items),
                    'picking_count': len(pickings),
                    'summary': summary,
                    'cause': lead.cause,
                    'impact': lead.impact,
                    'action_text': lead.action_text,
                    'records_text': ', '.join(where[:12]) + (t(" and %s more", len(where) - 12) if len(where) > 12 else ''),
                    'first_seen': min(f.found_on or now for f in items),
                    'last_seen': now,
                    'solved_on': False,
                    'is_root': False,
                    'root_case_id': False,
                    'child_count': 0,
                }
                case = existing.pop(key, None)
                if case:
                    case.write(vals)
                else:
                    case = self.sudo().create(dict(vals, key=key, company_id=company.id))
                Finding.browse([f.id for f in items]).filtered(lambda f, c=case: f.case_id != c).write(
                    {'case_id': case.id})
                touched |= case
            for case in existing.values():
                if case.state == 'open':
                    case.write({'state': 'solved', 'solved_on': now, 'is_root': False, 'root_case_id': False,
                                'child_count': 0})
            # Link symptoms to the product level cause that explains them.
            roots = {}
            for case in touched.filtered(lambda c: c.product_id and c.check_id.code in ROOT_CHECKS):
                current = roots.get(case.product_id.id)
                if not current or ROOT_CHECKS.index(case.check_id.code) < ROOT_CHECKS.index(current.check_id.code):
                    roots[case.product_id.id] = case
            for case in touched:
                root = roots.get(case.product_id.id) if case.product_id else False
                if root and root != case and case.check_id.code in EXPLAINED_CHECKS:
                    case.root_case_id = root
            for root in roots.values():
                children = touched.filtered(lambda c, r=root: c.root_case_id == r)
                if children:
                    root.write({'is_root': True, 'child_count': len(children)})
        return True


class PrismaDoctorDashboard(models.AbstractModel):
    _name = 'prisma.doctor.dashboard'
    _description = 'Inventory Doctor overview'

    AREA_ICONS = {
        'transfer': 'fa-truck', 'stock': 'fa-cubes', 'product': 'fa-cube', 'valuation': 'fa-money',
        'lot': 'fa-barcode', 'location': 'fa-map-marker', 'order': 'fa-file-text-o', 'setup': 'fa-cogs',
    }

    @api.model
    def get_data(self):
        t = self.env._
        companies = self.env.companies
        Case = self.env['prisma.doctor.case']
        Finding = self.env['prisma.doctor.finding']
        Health = self.env['prisma.doctor.product.health']
        Picking = self.env['stock.picking']
        now = fields.Datetime.now()
        cdom = [('company_id', 'in', companies.ids)]

        # Products
        health = dict(Health._read_group(cdom, ['status'], ['__count']))
        products_total = sum(health.values())
        products_ok = health.get('ok', 0)
        # Transfers
        open_dom = cdom + [('state', 'not in', ('draft', 'done', 'cancel'))]
        transfers_open = Picking.search_count(open_dom)
        blocked = Picking.search_count(open_dom + [('doctor_status', '=', 'blocked')])
        attention = Picking.search_count(open_dom + [('doctor_status', '=', 'warning')])
        late = Picking.search_count(open_dom + [('scheduled_date', '<', now)])
        transfers_ok = max(transfers_open - blocked - attention, 0)
        denominator = products_total + transfers_open
        score = round(100.0 * (products_ok + transfers_ok) / denominator) if denominator else 100

        # Diagnoses
        open_cases = Case.search(cdom + [('state', '=', 'open')])
        by_severity = {s: len(open_cases.filtered(lambda c, s=s: c.severity == s)) for s in RANK}
        scope_labels = dict(self.env['prisma.doctor.check']._fields['scope']._description_selection(self.env))
        areas = []
        for scope, label in scope_labels.items():
            cases = open_cases.filtered(lambda c, s=scope: c.scope == s)
            worst = min(cases.mapped('severity_rank'), default=3)
            areas.append({
                'scope': scope, 'label': label, 'icon': self.AREA_ICONS.get(scope, 'fa-circle'),
                'cases': len(cases), 'records': sum(cases.mapped('finding_count')),
                'severity': {0: 'blocker', 1: 'warning', 2: 'info'}.get(worst, 'ok'),
            })
        top = open_cases.filtered(lambda c: not c.root_case_id).sorted(
            lambda c: (c.severity_rank, not c.is_root, -c.finding_count, c.id))[:8]
        severity_labels = dict(Case._fields['severity']._description_selection(self.env))
        top_cases = [{
            'id': c.id, 'name': c.name, 'severity': c.severity, 'severity_label': severity_labels.get(c.severity),
            'summary': c.summary, 'count': c.finding_count, 'explains': c.child_count,
            'area': scope_labels.get(c.scope), 'action': c.action_text or '',
        } for c in top]

        # Value at risk (Inventory valuation installed)
        value = {}
        Product = self.env['product.product']
        if 'total_value' in Product._fields:
            currency = self.env.company.currency_id
            sick = Health.search(cdom + [('status', '!=', 'ok'), ('on_hand', '>', 0)]).product_id
            stocked = Health.search(cdom + [('on_hand', '>', 0)]).product_id
            total = sum(stocked.mapped('total_value'))
            at_risk = sum(sick.mapped('total_value'))
            value = {'total': currency.format(total), 'at_risk': currency.format(at_risk),
                     'share': round(100.0 * at_risk / total) if total else 0}

        # Trend over 30 days
        start = fields.Date.context_today(self) - timedelta(days=29)
        opened = dict((d.date() if hasattr(d, 'date') else d, n) for d, n in Finding._read_group(
            cdom + [('found_on', '>=', start)], ['found_on:day'], ['__count']))
        solved = dict((d.date() if hasattr(d, 'date') else d, n) for d, n in Finding._read_group(
            cdom + [('solved_on', '>=', start), ('state', '=', 'solved')], ['solved_on:day'], ['__count']))
        trend = []
        top_value = 1
        for i in range(30):
            day = start + timedelta(days=i)
            trend.append({'day': fields.Date.to_string(day), 'opened': opened.get(day, 0),
                          'solved': solved.get(day, 0)})
            top_value = max(top_value, opened.get(day, 0), solved.get(day, 0))
        fixes = self.env['prisma.doctor.fix.log'].search_count(cdom + [('create_date', '>=', start)]) \
            if 'company_id' in self.env['prisma.doctor.fix.log']._fields else \
            self.env['prisma.doctor.fix.log'].search_count([('create_date', '>=', start)])

        cron = self.env.ref('prisma_inventory_doctor.ir_cron_doctor_scan', raise_if_not_found=False)
        cron = cron.sudo() if cron else cron
        last_scan = max(Health.search(cdom, limit=1, order='checked_on desc').mapped('checked_on') or [False])
        return {
            'score': score,
            'score_label': t("Healthy") if score >= 90 else t("Needs attention") if score >= 70 else t("Needs care"),
            'last_scan': fields.Datetime.to_string(last_scan) if last_scan else False,
            'next_scan': fields.Datetime.to_string(cron.nextcall) if cron and cron.active else False,
            'is_manager': self.env.user.has_group('stock.group_stock_manager'),
            'products': {'total': products_total, 'ok': products_ok,
                         'warning': health.get('warning', 0) + health.get('info', 0),
                         'blocker': health.get('blocker', 0)},
            'transfers': {'open': transfers_open, 'blocked': blocked, 'attention': attention, 'late': late},
            'cases': by_severity, 'cases_total': len(open_cases),
            'areas': areas, 'top_cases': top_cases, 'value': value,
            'trend': trend, 'trend_max': top_value,
            'solved_30': sum(solved.values()), 'opened_30': sum(opened.values()), 'fixes_30': fixes,
        }

    @api.model
    def action_scan(self):
        if not self.env.user.has_group('stock.group_stock_manager'):
            raise AccessError(self.env._("Only inventory administrators can run a full scan."))
        self.env['stock.picking'].sudo()._cron_doctor_scan()
        return True
