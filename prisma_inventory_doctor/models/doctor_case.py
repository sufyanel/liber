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
    scope = fields.Selection(related='check_id.scope', store=True, string='Checked')
    area = fields.Selection(related='check_id.area', store=True, string='Area')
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
        company = self.env.company
        currency = company.currency_id
        engine = self.env['prisma.doctor.engine'].sudo().with_context(prisma_doctor_stats_cache={})
        k = engine._kpis(companies)
        Case = self.env['prisma.doctor.case']
        Finding = self.env['prisma.doctor.finding']
        Picking = self.env['stock.picking']
        Health = self.env['prisma.doctor.product.health']
        cdom = [('company_id', 'in', companies.ids)]
        open_cases = Case.search(cdom + [('state', '=', 'open')])

        def pct(value):
            return '%s%%' % value if value is not None else t('no data')

        def status(value, good, fair, higher=True):
            if value is None:
                return 'none'
            if higher:
                return 'ok' if value >= good else 'warn' if value >= fair else 'bad'
            return 'ok' if value <= good else 'warn' if value <= fair else 'bad'

        def count_status(n):
            return 'ok' if not n else 'warn'

        def area_cases(area):
            cases = open_cases.filtered(lambda c: c.area == area)
            return len(cases), cases.filtered(lambda c: c.severity == 'blocker')

        def findings(code):
            return Finding.search_count(cdom + [('state', '=', 'open'), ('check_id.code', '=', code)])

        open_dom = cdom + [('state', 'not in', ('draft', 'done', 'cancel'))]
        blocked = Picking.search_count(open_dom + [('doctor_status', '=', 'blocked')])
        attention = Picking.search_count(open_dom + [('doctor_status', '=', 'warning')])
        value = k['value']
        share = lambda amount: (' (%s%%)' % round(100.0 * amount / value)) if value else ''
        valuation_gap = 0.0
        if hasattr(company, 'get_inventory_accounting_value') and 'total_value' in self.env['product.product']._fields:
            for comp in companies:
                try:
                    inv = comp.with_company(comp).get_inventory_value()
                    acc = comp.with_company(comp).get_inventory_accounting_value()
                    valuation_gap += sum(inv.values()) - sum(acc.values())
                except Exception:  # missing accounts are their own finding
                    pass
        sections = []

        def section(area, label, rows):
            n, blockers = area_cases(area)
            sections.append({'area': area, 'label': label, 'rows': rows, 'cases': n, 'blockers': len(blockers)})

        section('accuracy', t("Accuracy"), [
            {'label': t("Inventory accuracy"), 'hint': t("Counts that matched the system, out of %s recounts (first counts excluded)", k['counts']),
             'value': pct(k['accuracy']), 'target': '97%', 'status': status(k['accuracy'], 97, 90)},
            {'label': t("Shrinkage"), 'hint': t("Stock lost in counts, at cost"),
             'value': currency.format(k['shrink']), 'target': '', 'status': 'warn' if k['shrink'] else 'ok'},
            {'label': t("Scrap"), 'hint': t("Scrapped stock, at cost"),
             'value': currency.format(k['scrap']), 'target': '', 'status': 'warn' if k['scrap'] else 'ok'},
            {'label': t("Stock that does not match its moves"), 'hint': t("Product and location pairs"),
             'value': str(findings('quant_vs_moves')), 'target': '0', 'status': count_status(findings('quant_vs_moves'))},
        ])
        section('availability', t("Availability"), [
            {'label': t("Order fill rate"), 'hint': t("Deliveries shipped complete, out of %s", k['deliveries']),
             'value': pct(k['fill_rate']), 'target': '95%', 'status': status(k['fill_rate'], 95, 85)},
            {'label': t("On time delivery"), 'hint': t("Validated by their deadline or scheduled date"),
             'value': pct(k['on_time']), 'target': '95%', 'status': status(k['on_time'], 95, 85)},
            {'label': t("Transfers blocked"), 'hint': t("Open transfers that cannot be validated"),
             'value': str(blocked), 'target': '0', 'status': 'bad' if blocked else 'ok'},
            {'label': t("Transfers needing attention"), 'hint': t("Not reserved, waiting or other warnings"),
             'value': str(attention), 'target': '', 'status': count_status(attention)},
        ])
        section('replenishment', t("Replenishment"), [
            {'label': t("Vendor on time"), 'hint': t("Receipts by their expected date, out of %s", k['receipts']),
             'value': pct(k['vendor_on_time']), 'target': '90%', 'status': status(k['vendor_on_time'], 90, 75)},
            {'label': t("Products short for confirmed orders"), 'hint': t("Per warehouse"),
             'value': str(findings('shortage')), 'target': '0', 'status': count_status(findings('shortage'))},
            {'label': t("Replenishment failing"), 'hint': t("Scheduler errors and rules that cannot supply"),
             'value': str(findings('replenish_failed') + findings('no_supply')), 'target': '0',
             'status': count_status(findings('replenish_failed') + findings('no_supply'))},
        ])
        section('aging', t("Stock levels and aging"), [
            {'label': t("Stock value"), 'hint': t("Stored products, all locations"),
             'value': currency.format(value), 'target': '', 'status': 'none'},
            {'label': t("Turnover"), 'hint': t("Times a year stock is used up"),
             'value': ('%sx' % k['turnover']) if k['turnover'] is not None else t('no data'), 'target': '',
             'status': 'none'},
            {'label': t("Days of supply"), 'hint': t("How long the stock lasts at the current pace"),
             'value': str(k['days_of_supply']) if k['days_of_supply'] is not None else t('no data'), 'target': '',
             'status': 'none'},
            {'label': t("Dead stock"), 'hint': t("%s products with no use for the dead stock period", k['dead_n']),
             'value': currency.format(k['dead']) + share(k['dead']), 'target': '', 'status': 'warn' if k['dead'] else 'ok'},
            {'label': t("Slow moving stock"), 'hint': t("%s products lasting longer than the slow period", k['slow_n']),
             'value': currency.format(k['slow']) + share(k['slow']), 'target': '', 'status': 'warn' if k['slow'] else 'ok'},
        ])
        section('valuation', t("Valuation"), [
            {'label': t("Inventory value not in the accounting"), 'hint': t("Inventory app value minus accounting balance"),
             'value': currency.format(valuation_gap), 'target': currency.format(0),
             'status': 'ok' if currency.is_zero(valuation_gap) else 'warn'},
            {'label': t("Products valued at zero or below"), 'hint': t("Stock with no cost or a negative value"),
             'value': str(findings('cost_zero') + findings('value_sign')), 'target': '0',
             'status': count_status(findings('cost_zero') + findings('value_sign'))},
        ])
        last_scan = max(Health.search(cdom, limit=1, order='checked_on desc').mapped('checked_on') or [False])
        ref = lambda xmlid: self.env.ref(xmlid).id
        return {
            'as_of': fields.Date.to_string(fields.Date.context_today(self)),
            'period': k['period'],
            'last_scan': fields.Datetime.to_string(last_scan) if last_scan else False,
            'is_manager': self.env.user.has_group('stock.group_stock_manager'),
            'sections': sections,
            'cases_total': len(open_cases),
            'blockers': len(open_cases.filtered(lambda c: c.severity == 'blocker')),
            'views': {
                'case_graph': ref('prisma_inventory_doctor.view_doctor_case_graph'),
                'case_list': ref('prisma_inventory_doctor.view_doctor_case_list'),
                'health_graph': ref('prisma_inventory_doctor.view_doctor_product_health_graph'),
            },
        }

    @api.model
    def action_scan(self):
        if not self.env.user.has_group('stock.group_stock_manager'):
            raise AccessError(self.env._("Only inventory administrators can run a full scan."))
        self.env['stock.picking'].sudo()._cron_doctor_scan()
        return True
