"""Problems: one line per cause, ordered the way a warehouse should work on them.

A check finds a symptom on one record. The same symptom shows up on many
records (ten deliveries waiting for one product), and one cause often
produces several symptoms (no route to replenish a product leaves it short,
which leaves its deliveries unreserved). A problem groups the records that
share a symptom, then links every problem to the deeper cause that explains
it, so the list shows causes first, with what they hold up, what is at
stake, the cure, and whether the problem keeps coming back.
"""
import logging

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError

from .doctor_catalog import EXPLAINS, GROUP_PER_CHECK, ROOT_ORDER, TIER_RANK, TIERS

_logger = logging.getLogger(__name__)

RANK = {'blocker': 0, 'warning': 1, 'info': 2}
# Findings grouped per product; the rest per record or per check.
PER_PRODUCT_SCOPES = ('transfer', 'order', 'product', 'stock', 'lot', 'valuation')
AVAILABILITY_CODES = ('not_enough_stock', 'mo_components', 'repair_parts', 'waiting_other')
# Cures that need a choice from the user, so they are not run for a whole problem at once.
INTERACTIVE_CURES = ('take_from_location',)


class PrismaDoctorCase(models.Model):
    _name = 'prisma.doctor.case'
    _description = 'Inventory Doctor problem'
    _order = 'state, tier_rank, total_value desc, finding_count desc, id'

    name = fields.Char('Problem', required=True, readonly=True)
    check_id = fields.Many2one('prisma.doctor.check', required=True, readonly=True, ondelete='cascade', index=True)
    scope = fields.Selection(related='check_id.scope', store=True, string='Checked')
    area = fields.Selection(related='check_id.area', store=True, string='Area')
    severity = fields.Selection([
        ('blocker', 'Blocks work'),
        ('warning', 'Needs attention'),
        ('info', 'Good to know'),
    ], readonly=True, required=True, default='warning')
    severity_rank = fields.Integer(readonly=True)
    tier = fields.Selection(TIERS, string='Urgency', readonly=True, default='tidy', required=True)
    tier_rank = fields.Integer(readonly=True, default=5)
    key = fields.Char(required=True, readonly=True, index=True)
    company_id = fields.Many2one('res.company', required=True, readonly=True, index=True)
    currency_id = fields.Many2one(related='company_id.currency_id')
    product_id = fields.Many2one('product.product', readonly=True, index=True)
    res_model = fields.Char(readonly=True)
    res_id = fields.Integer(readonly=True)
    record_name = fields.Char('Record', readonly=True)
    state = fields.Selection([('open', 'Open'), ('solved', 'Solved')], default='open', readonly=True, index=True)
    finding_ids = fields.One2many('prisma.doctor.finding', 'case_id', readonly=True)
    finding_count = fields.Integer('Seen on', readonly=True, help="Number of transfers, orders or records concerned.")
    picking_count = fields.Integer('Transfers', readonly=True)
    summary = fields.Text('What is wrong', readonly=True)
    symptoms = fields.Char('Holds up', readonly=True,
                           help="The transfers and orders this problem and the problems it causes hold up.")
    cause = fields.Text('Why', readonly=True)
    impact = fields.Text('If nothing is done', readonly=True)
    action_text = fields.Text('What to do', readonly=True)
    prevention = fields.Text(related='check_id.prevention', string='How to keep it away')
    records_text = fields.Text('Where', readonly=True)
    value = fields.Monetary('Own value at stake', readonly=True)
    total_value = fields.Monetary('At stake', readonly=True,
                                  help="Value of the stock concerned by this problem and by the problems it causes, "
                                       "at cost.")
    first_seen = fields.Datetime('Seen since', readonly=True)
    last_seen = fields.Datetime(readonly=True)
    solved_on = fields.Datetime('Solved on', readonly=True)
    recurrence_count = fields.Integer('Came back', readonly=True,
                                      help="How many times this problem came back after it was solved.")
    last_solved_on = fields.Datetime('Last solved', readonly=True)
    is_root = fields.Boolean('Root cause', readonly=True,
                             help="Explains other problems. Solve it and they go away.")
    root_case_id = fields.Many2one('prisma.doctor.case', 'Caused by', readonly=True, ondelete='set null', index=True)
    child_case_ids = fields.One2many('prisma.doctor.case', 'root_case_id', 'Problems it causes', readonly=True)
    child_count = fields.Integer('Causes', readonly=True, help='Number of other problems this one causes.')
    fix_id = fields.Many2one('prisma.doctor.fix', 'Cure', readonly=True, ondelete='set null')
    cure_description = fields.Text(related='fix_id.description', string='What the cure does')
    log_ids = fields.One2many('prisma.doctor.fix.log', 'case_id', string='Cures applied', readonly=True)
    last_cure_text = fields.Char('Treatment', compute='_compute_last_cure',
                                 help="The last cure applied to this problem, by whom and when.")
    cure_changes = fields.Boolean(related='fix_id.changes_data')
    cure_allowed = fields.Boolean(compute='_compute_cure_allowed')
    cure_count = fields.Integer('Cure for', compute='_compute_cure_allowed',
                                help="Open records the cure applies to.")

    _key_unique = models.Constraint('unique(key, company_id)', 'One problem per cause and company.')

    @api.depends_context('uid')
    @api.depends('fix_id', 'state', 'finding_ids.state', 'finding_ids.fix_id')
    def _compute_cure_allowed(self):
        for case in self:
            targets = case._cure_targets()
            case.cure_count = len(targets)
            case.cure_allowed = bool(case.state == 'open' and case.fix_id and targets
                                     and case.fix_id._user_allowed())

    def _compute_last_cure(self):
        logs = self.env['prisma.doctor.fix.log'].sudo().search([('case_id', 'in', self.ids)], order='id desc')
        for case in self:
            log = logs.filtered(lambda l, c=case: l.case_id == c)[:1]
            if not log:
                case.last_cure_text = False
                continue
            result = _("done") if log.result == 'done' else _("failed")
            case.last_cure_text = _("%(cure)s, %(result)s, %(date)s by %(user)s",
                                    cure=log.fix_id.name, result=result,
                                    date=fields.Date.to_string(fields.Datetime.context_timestamp(
                                        self, log.create_date).date()), user=log.user_id.name)

    def _cure_targets(self):
        self.ensure_one()
        if not self.fix_id:
            return self.env['prisma.doctor.finding']
        return self.finding_ids.filtered(lambda f: f.state == 'open' and f.fix_id == self.fix_id)

    # ------------------------------------------------------------------
    # Actions
    # ------------------------------------------------------------------
    def action_cure(self):
        """Apply the cure of each problem to every record it concerns."""
        engine = self.env['prisma.doctor.engine']
        done = failed = 0
        errors = []
        for case in self:
            if case.state != 'open' or not case.fix_id:
                continue
            if not case.fix_id._user_allowed():
                raise UserError(_("You are not allowed to use the cure %(cure)s. An Inventory administrator can "
                                  "change this in Inventory Doctor settings, Cures.", cure=case.fix_id.name))
            targets = case._cure_targets()
            if not case.fix_id.changes_data or case.fix_id.code in INTERACTIVE_CURES:
                if len(self) == 1 and targets:
                    return targets[0].action_apply_fix()
                continue
            ok, ko, messages = engine._apply_fix_batch(targets, case=case)
            done += ok
            failed += ko
            errors += messages
        engine._after_cure(self.mapped('finding_ids'), self.company_id)
        if failed:
            message = _("Cured %(done)s, could not cure %(failed)s: %(why)s",
                        done=done, failed=failed, why='; '.join(dict.fromkeys(errors))[:600])
            kind = 'warning'
        else:
            message = (_("Cured 1 record. The problem list is up to date.") if done == 1 else
                       _("Cured %s records. The problem list is up to date.", done))
            kind = 'success'
        return {
            'type': 'ir.actions.client', 'tag': 'display_notification',
            'params': {'title': _("Cure applied"), 'message': message, 'type': kind, 'sticky': bool(failed),
                       'next': {'type': 'ir.actions.client', 'tag': 'soft_reload'}},
        }

    def action_open_findings(self):
        self.ensure_one()
        action = self.env['ir.actions.act_window']._for_xml_id('prisma_inventory_doctor.action_doctor_finding')
        cases = self | self._descendants()
        action.update(domain=[('case_id', 'in', cases.ids)], context={'search_default_open': 1},
                      name=self.name)
        return action

    def action_open_pickings(self):
        self.ensure_one()
        cases = self | self._descendants()
        pickings = cases.finding_ids.filtered(lambda f: f.state == 'open').picking_id
        return {'type': 'ir.actions.act_window', 'res_model': 'stock.picking', 'name': self.name,
                'view_mode': 'list,form', 'views': [(False, 'list'), (False, 'form')],
                'domain': [('id', 'in', pickings.ids)]}

    def action_open_record(self):
        self.ensure_one()
        if self.res_model and self.res_id and self.res_model in self.env:
            return {'type': 'ir.actions.act_window', 'res_model': self.res_model, 'res_id': self.res_id,
                    'view_mode': 'form', 'views': [(False, 'form')]}
        if self.product_id:
            return {'type': 'ir.actions.act_window', 'res_model': 'product.template',
                    'res_id': self.product_id.product_tmpl_id.id, 'view_mode': 'form', 'views': [(False, 'form')]}
        return False

    def action_open_product(self):
        self.ensure_one()
        return self.env['prisma.doctor.examine'].open_product(self.product_id, self.company_id)

    def action_ignore(self):
        if not self.env.user.has_group('stock.group_stock_manager'):
            raise AccessError(_("Only inventory administrators can ignore a problem."))
        self.finding_ids.filtered(lambda f: f.state == 'open').action_ignore()
        self.env['prisma.doctor.case']._rebuild(self.company_id)
        return {'type': 'ir.actions.client', 'tag': 'soft_reload'}

    def _descendants(self):
        result = self.browse()
        todo = self.child_case_ids
        while todo:
            result |= todo
            todo = todo.child_case_ids - result
        return result

    # ------------------------------------------------------------------
    # Building
    # ------------------------------------------------------------------
    @api.model
    def _case_key(self, finding):
        check = finding.check_id
        if check.code in GROUP_PER_CHECK:
            return 'c:%s' % check.id, 'check'
        if finding.product_id and finding.scope in PER_PRODUCT_SCOPES:
            return 'p:%s:%s' % (check.id, finding.product_id.id), 'product'
        if finding.res_model and finding.scope in ('setup', 'valuation', 'order'):
            return 'r:%s:%s:%s' % (check.id, finding.res_model, finding.res_id), 'record'
        return 'c:%s' % check.id, 'check'

    @api.model
    def _measure(self, finding):
        """Quantity and value concerned by one finding, at the product cost."""
        if finding.value:
            return finding.quantity, finding.value
        product = finding.product_id
        if not product:
            return 0.0, 0.0
        qty = finding.quantity
        if not qty:
            move = finding.move_id
            if move and move.state not in ('done', 'cancel'):
                reserved = sum(move.move_line_ids.mapped('quantity_product_uom'))
                qty = max(move.product_qty - reserved, 0.0) if finding.check_id.code in AVAILABILITY_CODES \
                    else move.product_qty
            elif finding.quant_id:
                qty = abs(finding.quant_id.quantity)
            elif finding.scope in ('product', 'lot', 'valuation', 'location') and finding.check_id.tier in (
                    'money', 'numbers'):
                qty = product.with_company(finding.company_id).qty_available
        cost = product.with_company(finding.company_id).standard_price or 0.0
        return qty, abs(qty * cost)

    @api.model
    def _symptoms_text(self, findings):
        """What the findings hold up, in words: deliveries, receipts, orders."""
        t = self.env._
        open_findings = findings.filtered(lambda f: f.state == 'open')
        pickings = open_findings.picking_id
        counts = []
        kinds = [('outgoing', t("delivery"), t("deliveries")), ('incoming', t("receipt"), t("receipts")),
                 ('internal', t("internal transfer"), t("internal transfers"))]
        for code, one, many in kinds:
            n = len(pickings.filtered(lambda p, c=code: p.picking_type_code == c))
            if n:
                counts.append('%s %s' % (n, one if n == 1 else many))
        others = len(pickings.filtered(lambda p: p.picking_type_code not in ('outgoing', 'incoming', 'internal')))
        if others:
            counts.append(t("%s other transfers", others) if others > 1 else t("1 other transfer"))
        orders = {}
        for finding in open_findings.filtered(lambda f: not f.picking_id and f.res_model):
            orders.setdefault(finding.res_model, set()).add(finding.res_id)
        labels = {'mrp.production': (t("manufacturing order"), t("manufacturing orders")),
                  'repair.order': (t("repair"), t("repairs")),
                  'sale.order': (t("sales order"), t("sales orders")),
                  'purchase.order': (t("purchase"), t("purchases"))}
        for model, ids in orders.items():
            if model in labels:
                one, many = labels[model]
                counts.append('%s %s' % (len(ids), one if len(ids) == 1 else many))
        if not counts:
            return False
        if len(counts) > 1:
            return t("Holds up %(list)s and %(last)s", list=', '.join(counts[:-1]), last=counts[-1])
        return t("Holds up %s", counts[0])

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
            values = {}
            for key, (kind, items) in groups.items():
                items.sort(key=lambda f: (RANK.get(f.severity, 3), f.id))
                lead = items[0]
                check = lead.check_id
                records = Finding.browse([f.id for f in items])
                pickings = records.picking_id
                where = [f.picking_id.name or f.record_name or f.location_id.display_name or f.lot_id.name
                         or f.product_id.display_name for f in items]
                where = [w for w in dict.fromkeys(where) if w]
                if kind == 'check' and len(records.product_id) > 1:
                    name = t("%(check)s: %(count)s products", check=check.name, count=len(records.product_id))
                elif kind == 'check' and len(pickings) > 1:
                    name = t("%(check)s: %(count)s transfers", check=check.name, count=len(pickings))
                elif kind == 'check' and len(records.product_id) == 1:
                    name = '%s: %s' % (check.name, lead.product_id.display_name)
                elif kind == 'product':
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
                elif kind == 'check' and len(records.product_id) > 1:
                    products = records.product_id
                    summary = t("%(count)s products: %(list)s.", count=len(products),
                                list=', '.join(products[:6].mapped('display_name'))
                                + (t(" and %s more", len(products) - 6) if len(products) > 6 else ''))
                    summary += ' ' + t("For example: %s", lead.message)
                elif pickings and len(pickings) == len(items):
                    names = pickings.mapped('name')
                    summary = t("On %(count)s transfers: %(list)s.", count=len(items), list=', '.join(names[:6])
                                + (t(" and %s more", len(names) - 6) if len(names) > 6 else ''))
                    if kind == 'product':
                        summary += ' ' + t("For example: %s", lead.message)
                else:
                    summary = t("On %(count)s records: %(list)s.", count=len(items), list=', '.join(where[:6])
                                + (t(" and %s more", len(where) - 6) if len(where) > 6 else ''))
                value = 0.0
                for finding in items:
                    qty, amount = self._measure(finding)
                    value += amount
                    if not finding.value and amount:
                        finding.write({'quantity': qty, 'value': amount})
                tier = check.tier or 'tidy'
                if lead.severity == 'blocker':
                    tier = 'stop'
                elif lead.severity == 'info' and tier in ('stop', 'risk'):
                    tier = 'tidy'
                cure = next((f.fix_id for f in items if f.fix_id and f.fix_id.changes_data), False) or \
                    next((f.fix_id for f in items if f.fix_id), False)
                vals = {
                    'name': name,
                    'check_id': check.id,
                    'severity': lead.severity,
                    'severity_rank': RANK.get(lead.severity, 3),
                    'tier': tier,
                    'tier_rank': TIER_RANK[tier],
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
                    'value': value,
                    'fix_id': cure.id if cure else False,
                    'last_seen': now,
                    'solved_on': False,
                    'is_root': False,
                    'root_case_id': False,
                    'child_count': 0,
                }
                case = existing.pop(key, None)
                if case:
                    if case.state == 'solved':
                        # Solved before and back again: keep the history, count the return.
                        vals.update(recurrence_count=case.recurrence_count + 1, last_solved_on=case.solved_on,
                                    first_seen=min(f.found_on or now for f in items))
                    case.write(vals)
                else:
                    case = self.sudo().create(dict(vals, key=key, company_id=company.id,
                                                   first_seen=min(f.found_on or now for f in items)))
                records.filtered(lambda f, c=case: f.case_id != c).write({'case_id': case.id})
                touched |= case
                values[case.id] = value
            for case in existing.values():
                if case.state == 'open':
                    case.write({'state': 'solved', 'solved_on': now, 'is_root': False, 'root_case_id': False,
                                'child_count': 0, 'symptoms': False})
            self._link_causes(touched, values)
        return True

    @api.model
    def _link_causes(self, cases, values):
        """Link every problem to the deepest cause that explains it, then total what each cause holds up."""
        t = self.env._
        by_product = {}
        for case in cases:
            if case.product_id:
                by_product.setdefault(case.product_id.id, {})[case.check_id.code] = case
        # Receipts and earlier steps that cannot be validated: what waits for them is explained by their blocker.
        blocker_by_picking = {}
        for case in cases.filtered(lambda c: c.tier == 'stop' and c.scope == 'transfer'):
            for finding in case.finding_ids.filtered(lambda f: f.state == 'open' and f.picking_id):
                current = blocker_by_picking.get(finding.picking_id.id)
                if not current or case.tier_rank < current.tier_rank:
                    blocker_by_picking[finding.picking_id.id] = case
        parent = {}
        for case in cases:
            code = case.check_id.code
            candidates = []
            if code in EXPLAINS['receipt_blocked'] and blocker_by_picking:
                waited = case.finding_ids.filtered(
                    lambda f: f.state == 'open' and (f.verdict in ('incoming', 'incoming_late')
                                                     or f.check_id.code == 'waiting_other')).related_picking_ids
                for picking in waited:
                    blocker = blocker_by_picking.get(picking.id)
                    if blocker and blocker != case:
                        candidates.append((ROOT_ORDER.index('receipt_blocked'), blocker))
                        break
            for root_code in ROOT_ORDER:
                if root_code == 'receipt_blocked' or code not in EXPLAINS.get(root_code, ()):
                    continue
                root = by_product.get(case.product_id.id, {}).get(root_code) if case.product_id else False
                if root and root != case:
                    candidates.append((ROOT_ORDER.index(root_code), root))
            if candidates:
                parent[case.id] = min(candidates, key=lambda c: c[0])[1]
        # Follow each chain to its top, so a symptom points at the deepest cause (and never loops).
        top = {}
        for case in cases:
            seen = {case.id}
            current = parent.get(case.id)
            while current and current.id not in seen and parent.get(current.id):
                seen.add(current.id)
                current = parent[current.id]
            if current and current.id not in seen:
                top[case.id] = current
        children = {}
        for case in cases:
            root = top.get(case.id)
            if root:
                case.root_case_id = root
                children.setdefault(root.id, self.browse())
                children[root.id] |= case
        for case in cases:
            kids = children.get(case.id, self.browse())
            # Symptoms of one product describe the same missing units (short, not reserved, waiting): count the
            # largest figure per product once, then add up the products.
            per_product = {}
            for member in case | kids:
                key = member.product_id.id or ('case', member.id)
                per_product[key] = max(per_product.get(key, 0.0), values.get(member.id, 0.0))
            total = sum(per_product.values())
            findings = case.finding_ids | kids.finding_ids
            vals = {'total_value': total, 'symptoms': self._symptoms_text(findings)}
            if kids:
                tier_rank = min([case.tier_rank] + kids.mapped('tier_rank'))
                vals.update(is_root=True, child_count=len(kids), tier_rank=tier_rank,
                            tier=TIERS[tier_rank - 1][0])
                names = kids.sorted(lambda k: (k.tier_rank, k.id)).mapped('name')
                listed = '; '.join(names[:5]) + (t(" and %s more", len(names) - 5) if len(names) > 5 else '')
                explains = (t("This causes 1 other problem: %s.", listed) if len(kids) == 1 else
                            t("This causes %(count)s other problems: %(list)s.", count=len(kids), list=listed))
                if explains not in (case.summary or ''):
                    vals['summary'] = '%s\n%s' % (case.summary or '', explains)
            case.write(vals)


class PrismaDoctorVitals(models.Model):
    """The vital signs of the inventory, saved by each scan so the page opens at once."""
    _name = 'prisma.doctor.vitals'
    _description = 'Inventory Doctor vital signs'
    _order = 'date desc, id desc'

    company_id = fields.Many2one('res.company', required=True, index=True, readonly=True)
    date = fields.Date(required=True, index=True, readonly=True)
    computed_on = fields.Datetime(readonly=True)
    data = fields.Json(readonly=True)

    _company_date_unique = models.Constraint('unique(company_id, date)', 'One record per company and day.')

    @api.model
    def _store(self, companies):
        engine = self.env['prisma.doctor.engine'].sudo()
        today = fields.Date.context_today(self)
        now = fields.Datetime.now()
        for company in companies:
            data = engine.with_company(company)._vital_signs(company)
            row = self.sudo().search([('company_id', '=', company.id), ('date', '=', today)], limit=1)
            if row:
                row.write({'data': data, 'computed_on': now})
            else:
                self.sudo().create({'company_id': company.id, 'date': today, 'data': data, 'computed_on': now})
        return True


class PrismaDoctorDashboard(models.AbstractModel):
    _name = 'prisma.doctor.dashboard'
    _description = 'Inventory Doctor vital signs page'

    @api.model
    def get_data(self):
        """Read the vital signs saved by the last scan: no heavy query when the page opens."""
        t = self.env._
        company = self.env.company
        Vitals = self.env['prisma.doctor.vitals'].sudo()
        rows = Vitals.search([('company_id', '=', company.id)], limit=40)
        if not rows:
            Vitals._store(company)
            rows = Vitals.search([('company_id', '=', company.id)], limit=40)
        latest = rows[:1]
        data = dict(latest.data or {})
        week = rows.filtered(lambda r: (latest.date - r.date).days >= 7)[:1]
        before = (week.data or {}).get('measures', {}) if week else {}
        Case = self.env['prisma.doctor.case']
        cdom = [('company_id', '=', company.id), ('state', '=', 'open'), ('root_case_id', '=', False)]
        tiers = []
        for code, label in TIERS:
            group = Case.search(cdom + [('tier', '=', code)])
            tiers.append({'tier': code, 'label': t(label), 'count': len(group),
                          'value': company.currency_id.format(sum(group.mapped('total_value')))})
        for section in data.get('sections', []):
            for row in section.get('rows', []):
                old = before.get(row.get('key'))
                row['before'] = old.get('text') if isinstance(old, dict) else False
        ref = lambda xmlid: self.env.ref(xmlid).id  # noqa: E731
        return dict(data, **{
            'computed_on': fields.Datetime.to_string(latest.computed_on) if latest.computed_on else False,
            'is_manager': self.env.user.has_group('stock.group_stock_manager'),
            'tiers': tiers,
            'company': company.name,
            'views': {
                'case_list': ref('prisma_inventory_doctor.view_doctor_case_list'),
                'health_graph': ref('prisma_inventory_doctor.view_doctor_product_health_graph'),
            },
        })

    @api.model
    def action_scan(self):
        if not self.env.user.has_group('stock.group_stock_manager'):
            raise AccessError(self.env._("Only inventory administrators can run a full scan."))
        self.env['stock.picking'].sudo()._cron_doctor_scan(force=True)
        return True
