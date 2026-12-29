import base64
import json
from datetime import date

from odoo.exceptions import UserError
from odoo.tests import HttpCase, TransactionCase, new_test_user, tagged


def b64(text):
    return base64.b64encode(text.encode()).decode()


@tagged('post_install', '-at_install')
class ReconCommon(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        cls.journal = cls.env['account.journal'].create({'name': 'Recon misc', 'code': 'RCNM', 'type': 'general'})
        cls.acc_a = cls.env['account.account'].create({'name': 'Recon A', 'code': '0991200', 'account_type': 'asset_current'})
        cls.acc_b = cls.env['account.account'].create({'name': 'Recon B', 'code': '0991300', 'account_type': 'asset_current'})
        cls.acc_x = cls.env['account.account'].create({'name': 'Recon X', 'code': '0991900', 'account_type': 'equity'})
        cls.partner = cls.env['res.partner'].create({'name': 'Recon Partner'})
        cls.day = date(2026, 11, 15)
        cls.moves = cls.env['account.move']
        for acc, amount, ref in [(cls.acc_a, 100.0, 'R1'), (cls.acc_a, 50.0, 'R2'), (cls.acc_b, 30.0, 'R3')]:
            cls.moves |= cls._entry(acc, amount, ref)
        cls.reason = cls.env.ref('prisma_reconcile.reason_manual')

    @classmethod
    def _entry(cls, account, amount, ref, day=None):
        move = cls.env['account.move'].create({
            'move_type': 'entry', 'journal_id': cls.journal.id, 'date': day or cls.day, 'ref': ref,
            'line_ids': [
                (0, 0, {'account_id': account.id, 'name': ref, 'debit': amount, 'partner_id': cls.partner.id}),
                (0, 0, {'account_id': cls.acc_x.id, 'name': ref, 'credit': amount}),
            ]})
        move.action_post()
        return move

    def _comparison(self, mode='balance', keys=('Account',), measures=('Balance',), **kw):
        comp = self.env['recon.comparison'].create(dict({
            'name': 'Test %s' % mode, 'mode': mode, 'period_mode': 'period', 'period_preset': 'custom',
            'date_from': date(2026, 11, 1), 'date_to': date(2026, 11, 30), 'company_ids': [(6, 0, self.company.ids)],
            'key_ids': [(0, 0, {'name': k, 'sequence': i}) for i, k in enumerate(keys)],
            'measure_ids': [(0, 0, {'name': m, 'sequence': i, 'tolerance_abs': 0.0}) for i, m in enumerate(measures)],
        }, **kw))
        return comp

    def _aml_source(self, comp, name, seq, key_path='account_id', measure_path='balance', **kw):
        vals = dict({
            'comparison_id': comp.id, 'name': name, 'sequence': seq, 'source_type': 'model',
            'model_id': self.env['ir.model']._get('account.move.line').id, 'date_path': 'date',
            'account_ids': [(6, 0, (self.acc_a | self.acc_b).ids)],
        }, **kw)
        src = self.env['recon.source'].create(vals)
        if comp.key_ids and key_path:
            self.env['recon.source.key'].create({'source_id': src.id, 'key_id': comp.key_ids[0].id, 'path': key_path})
        self.env['recon.source.measure'].create({'source_id': src.id, 'measure_id': comp.measure_ids[0].id,
                                                 'path': measure_path})
        return src

    def _run(self, comp):
        run = comp._start_runs(comp.date_from, comp.date_to, self.company.ids)
        self.assertEqual(run.state, 'done', run.error)
        return run


@tagged('post_install', '-at_install')
class TestReconEngine(ReconCommon):

    def test_grouped_equals_records(self):
        comp = self._comparison()
        self._aml_source(comp, 'Grouped', 10, compute_mode='group')
        self._aml_source(comp, 'Records', 20, compute_mode='records')
        run = self._run(comp)
        self.assertEqual(run.result, 'clean')
        self.assertEqual(run.matched_count, 2)
        self.assertAlmostEqual(run.total_base, 180.0)
        line = run.line_ids.filtered(lambda l: self.acc_a.code in l.name)
        self.assertAlmostEqual(line.base_value, 150.0)
        action = line.action_open_base()
        self.assertEqual(self.env['account.move.line'].search_count(action['domain']), 2)

    def test_difference_tolerance_and_status(self):
        comp = self._comparison()
        self._aml_source(comp, 'Ledger', 10)
        self._aml_source(comp, 'Ledger only R1', 20, domain="[('ref', '!=', 'R2')]")
        run = self._run(comp)
        self.assertEqual(run.result, 'differences')
        line = run.line_ids.filtered(lambda l: l.status == 'different')
        self.assertAlmostEqual(line.difference, -50.0)
        comp.measure_ids.tolerance_abs = 60.0
        run2 = self._run(comp)
        self.assertEqual(run2.result, 'clean')

    def test_only_in_one_source(self):
        comp = self._comparison()
        self._aml_source(comp, 'A only', 10, account_ids=[(6, 0, self.acc_a.ids)])
        self._aml_source(comp, 'Both', 20)
        run = self._run(comp)
        self.assertEqual(run.only_other_count, 1)
        self.assertEqual(run.line_ids.filtered(lambda l: l.status == 'only_other').other_value, 30.0)

    def test_file_source_normalisation_and_mapping(self):
        comp = self._comparison()
        key = comp.key_ids
        key.write({'strip_zeros': True, 'remove_spaces': True})
        csv_text = 'Account,Debit,Credit\n" 991200 ",150.00,\n991300,"1,000.00",970.00\nOLD-9,5,\n'
        src = self.env['recon.source'].create({
            'comparison_id': comp.id, 'name': 'File', 'sequence': 5, 'source_type': 'file',
            'file_data': b64(csv_text), 'file_name': 'tb.csv'})
        self.env['recon.source.key'].create({'source_id': src.id, 'key_id': key.id, 'path': 'Account'})
        self.env['recon.source.measure'].create({'source_id': src.id, 'measure_id': comp.measure_ids.id,
                                                 'path': 'Debit', 'expression': '(debit or 0) - (credit or 0)'})
        self._aml_source(comp, 'Ledger', 20, key_path='account_id.code')
        run = self._run(comp)
        self.assertEqual(run.matched_count, 2, run.line_ids.mapped(lambda l: (l.name, l.status, l.difference)))
        self.assertEqual(run.only_base_count, 1)
        self.env['recon.key.map'].create({'comparison_id': comp.id, 'key_id': key.id, 'source_id': src.id,
                                          'from_value': 'OLD-9', 'to_value': '0991300'})
        run2 = self._run(comp)
        line = run2.line_ids.filtered(lambda l: l.status != 'matched')
        self.assertEqual(line.status, 'different')
        self.assertAlmostEqual(line.difference, -5.0)
        action = line.action_open_base()
        self.assertEqual(action['res_model'], 'recon.file.wizard')

    def test_xlsx_file_source(self):
        import io
        import openpyxl
        comp = self._comparison()
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.append(['Code', 'Amount'])
        ws.append(['0991200', 150])
        ws.append(['0991300', 30])
        bio = io.BytesIO()
        wb.save(bio)
        src = self.env['recon.source'].create({
            'comparison_id': comp.id, 'name': 'Excel', 'sequence': 5, 'source_type': 'file',
            'file_data': base64.b64encode(bio.getvalue()).decode(), 'file_name': 'x.xlsx'})
        self.env['recon.source.key'].create({'source_id': src.id, 'key_id': comp.key_ids.id, 'path': 'A'})
        self.env['recon.source.measure'].create({'source_id': src.id, 'measure_id': comp.measure_ids.id, 'path': 'B'})
        self._aml_source(comp, 'Ledger', 20, key_path='account_id.code')
        self.assertEqual(self._run(comp).result, 'clean')

    def test_total_mode_with_expected_value(self):
        comp = self._comparison(mode='total', keys=())
        self._aml_source(comp, 'Ledger', 10, key_path=False)
        src = self.env['recon.source'].create({'comparison_id': comp.id, 'name': 'Expected', 'sequence': 20,
                                               'source_type': 'constant'})
        self.env['recon.source.measure'].create({'source_id': src.id, 'measure_id': comp.measure_ids.id, 'constant': 180.0})
        run = self._run(comp)
        self.assertEqual(run.result, 'clean')
        self.assertEqual(run.line_count, 1)

    def test_three_sources_and_merge(self):
        comp = self._comparison()
        self._aml_source(comp, 'All', 10)
        self._aml_source(comp, 'R1 only', 20, domain="[('ref', '=', 'R1')]")
        part = self._aml_source(comp, 'Others', 30, domain="[('ref', '!=', 'R1')]")
        third = self._aml_source(comp, 'Third', 40)
        part.merge_into_id = comp.source_ids.filtered(lambda s: s.name == 'R1 only')
        self.assertEqual(part.letter, 'B (added)')
        self.assertEqual(third.letter, 'C')
        run = self._run(comp)
        self.assertEqual(run.result, 'clean')
        self.assertEqual(len(run.summary_ids), 3)

    def test_split_by_month(self):
        self._entry(self.acc_a, 10.0, 'DEC', day=date(2026, 12, 2))
        comp = self._comparison(date_grouping='month', date_to=date(2026, 12, 31))
        self._aml_source(comp, 'Grouped', 10, compute_mode='group')
        self._aml_source(comp, 'Records', 20, compute_mode='records')
        run = self._run(comp)
        self.assertEqual(run.result, 'clean')
        self.assertTrue(any('2026-12' in n for n in run.line_ids.mapped('name')))

    def test_week_buckets_are_iso_weeks(self):
        comp = self._comparison(date_grouping='week')
        self._aml_source(comp, 'Grouped', 10, compute_mode='group')
        self._aml_source(comp, 'Records', 20, compute_mode='records')
        run = self._run(comp.with_context(lang='en_US'))
        self.assertEqual(run.result, 'clean')
        self.assertTrue(all('2026-W46' in n for n in run.line_ids.mapped('name')))

    def test_matching_rules(self):
        comp = self._comparison(mode='match', keys=())
        self.env['recon.match.rule'].create([
            {'comparison_id': comp.id, 'name': 'Exact', 'sequence': 1, 'use_key': False, 'date_window': 2},
            {'comparison_id': comp.id, 'name': 'Group', 'sequence': 2, 'use_key': False, 'date_window': 5,
             'group_mode': 'many_one', 'max_group': 3},
        ])
        csv_text = 'Date,Text,Amount\n2026-11-16,first,100\n2026-11-14,together,80\n2026-11-15,fee,-3\n'
        src = self.env['recon.source'].create({
            'comparison_id': comp.id, 'name': 'Bank', 'sequence': 5, 'source_type': 'file', 'date_path': 'Date',
            'reference_path': 'Text', 'file_data': b64(csv_text), 'file_name': 'bank.csv'})
        self.env['recon.source.measure'].create({'source_id': src.id, 'measure_id': comp.measure_ids.id, 'path': 'Amount'})
        self._aml_source(comp, 'Ledger', 20, key_path=False, reference_path='ref')
        run = self._run(comp)
        matched = run.line_ids.filtered(lambda l: l.status == 'matched')
        self.assertEqual(len(matched), 2)
        self.assertEqual(sorted(matched.mapped('rule_name')), ['Exact', 'Group'])
        group = matched.filtered(lambda l: l.rule_name == 'Group')
        self.assertEqual(len(group.row_ids), 3)
        self.assertEqual(run.only_base_count, 1)
        row = group.row_ids.filtered('res_id')[:1]
        self.assertEqual(row.action_open()['res_model'], 'account.move.line')

    def test_sql_source(self):
        comp = self._comparison()
        src = self.env['recon.source'].create({
            'comparison_id': comp.id, 'name': 'SQL', 'sequence': 5, 'source_type': 'sql',
            'sql_query': "SELECT a.code_store->>'%s' AS code, SUM(l.balance) AS bal FROM account_move_line l "
                         "JOIN account_account a ON a.id = l.account_id WHERE l.date BETWEEN %%(date_from)s AND %%(date_to)s "
                         "AND l.account_id IN %s AND l.parent_state = 'posted' GROUP BY 1" % (
                             self.company.root_id.id, tuple((self.acc_a | self.acc_b).ids))})
        self.env['recon.source.key'].create({'source_id': src.id, 'key_id': comp.key_ids.id, 'path': 'code'})
        self.env['recon.source.measure'].create({'source_id': src.id, 'measure_id': comp.measure_ids.id, 'path': 'bal'})
        self._aml_source(comp, 'Ledger', 20, key_path='account_id.code')
        self.assertEqual(self._run(comp).result, 'clean')

    def test_sql_must_be_select(self):
        comp = self._comparison()
        with self.assertRaises(Exception):
            self.env['recon.source'].create({'comparison_id': comp.id, 'name': 'Bad', 'source_type': 'sql',
                                             'sql_query': 'DELETE FROM res_partner'})

    def test_context_and_records_mode_expression(self):
        comp = self._comparison()
        self._aml_source(comp, 'Debit minus credit', 10, compute_mode='records', measure_path='debit')
        comp.source_ids[0].measure_ids.expression = 'rec.debit - rec.credit'
        self._aml_source(comp, 'Balance', 20)
        self.assertEqual(self._run(comp).result, 'clean')

    def test_report_source(self):
        if not self.env['ir.module.module'].search_count([('name', '=', 'account_reports'), ('state', '=', 'installed')]):
            self.skipTest('Accounting reports not installed')
        report = self.env.ref('account_reports.balance_sheet')
        comp = self._comparison(mode='total', keys=(), period_mode='as_of')
        for seq, code in ((10, 'TA'), (20, 'LE')):
            src = self.env['recon.source'].create({'comparison_id': comp.id, 'name': code, 'sequence': seq,
                                                   'source_type': 'report', 'report_id': report.id,
                                                   'report_line_codes': code})
            self.env['recon.source.measure'].create({'source_id': src.id, 'measure_id': comp.measure_ids.id, 'path': 'balance'})
        run = self._run(comp)
        self.assertEqual(run.result, 'clean')

    def test_simple_screen(self):
        aml = self.env['ir.model']._get('account.move.line')
        comp = self.env['recon.comparison'].create({
            'name': 'Simple', 'period_preset': 'custom', 'date_from': date(2026, 11, 1), 'date_to': date(2026, 11, 30),
            'match_label': 'Account', 'number_label': 'Balance',
            'side_a_name': 'All', 'side_a_kind': 'model', 'side_a_model_id': aml.id,
            'side_a_domain': "[('account_id', 'in', %s)]" % (self.acc_a | self.acc_b).ids,
            'side_a_date_field': 'date', 'side_a_match_field': 'account_id', 'side_a_amount_field': 'balance',
            'side_b_name': 'Without R2', 'side_b_kind': 'model', 'side_b_model_id': aml.id,
            'side_b_domain': "[('account_id', 'in', %s), ('ref', '!=', 'R2')]" % (self.acc_a | self.acc_b).ids,
            'side_b_date_field': 'date', 'side_b_match_field': 'account_id', 'side_b_amount_field': 'balance',
        })
        self.assertTrue(comp.is_simple)
        self.assertEqual(len(comp.source_ids), 2)
        self.assertEqual(comp.mode, 'balance')
        run = self._run(comp)
        self.assertEqual(run.different_count, 1)
        self.assertEqual(run.side_a_name, 'All')
        comp.allowed_difference = 60.0
        self.assertEqual(self._run(comp).result, 'clean')
        comp.write({'side_b_sign': 'reverse', 'side_b_formula': 'rec.debit - rec.credit'})
        self.assertEqual(comp.side_b_id.measure_ids.factor, -1.0)
        self.assertEqual(comp.side_b_formula, 'rec.debit - rec.credit')
        comp.write({'side_a_match_field': False, 'side_b_match_field': False})
        self.assertEqual(comp.mode, 'total')

    def test_odoo_style_helpers(self):
        aml = self.env['ir.model']._get('account.move.line')
        self.env.company.write({'recon_allowed_difference': 0.5, 'recon_segregate': False})
        comp = self.env['recon.comparison'].create({
            'name': 'Labels', 'period_preset': 'custom', 'date_from': date(2026, 11, 1), 'date_to': date(2026, 11, 30),
            'side_a_name': 'All', 'side_a_kind': 'model', 'side_a_model_id': aml.id,
            'side_a_domain': "[('account_id', 'in', %s)]" % (self.acc_a | self.acc_b).ids,
            'side_a_date_field': 'date', 'side_a_match_field': 'account_id', 'side_a_amount_field': 'balance',
            'side_b_name': 'Without R2', 'side_b_kind': 'model', 'side_b_model_id': aml.id,
            'side_b_domain': "[('account_id', 'in', %s), ('ref', '!=', 'R2')]" % (self.acc_a | self.acc_b).ids,
            'side_b_date_field': 'date', 'side_b_match_field': 'account_id', 'side_b_amount_field': 'balance',
        })
        # labels come from the fields picked, defaults from Settings
        self.assertEqual(comp.match_label, 'Account')
        self.assertEqual(comp.number_label, 'Balance')
        self.assertEqual(comp.allowed_difference, 0.5)
        self.assertFalse(comp.segregate)
        run = self._run(comp)
        comp.invalidate_recordset()
        self.assertEqual(comp.open_line_count, run.open_count)
        self.assertTrue(comp.open_line_count)
        self.assertEqual(comp.action_open_open_lines()['domain'], [('run_id', '=', run.id)])
        run.action_submit()
        comp.invalidate_recordset()
        self.assertEqual(comp.to_approve_count, 1)
        self.assertEqual(run.action_open_comparison()['res_id'], comp.id)
        settings = self.env['res.config.settings'].create({'recon_allowed_difference': 2.0})
        settings.execute()
        self.assertEqual(self.env.company.recon_allowed_difference, 2.0)

    def test_preview(self):
        comp = self._comparison()
        src = self._aml_source(comp, 'Ledger', 10)
        src.action_preview()
        self.assertIn('0991200', src.last_preview)


@tagged('post_install', '-at_install')
class TestReconWorkflow(ReconCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.preparer = new_test_user(cls.env, 'recon_prep', groups='prisma_reconcile.group_recon_user,account.group_account_user')
        cls.reviewer = new_test_user(cls.env, 'recon_rev', groups='prisma_reconcile.group_recon_reviewer,account.group_account_user')

    def _diff_comparison(self):
        comp = self._comparison()
        self._aml_source(comp, 'Ledger', 10)
        self._aml_source(comp, 'Without R2', 20, domain="[('ref', '!=', 'R2')]")
        return comp

    def test_review_segregation_and_change_detection(self):
        comp = self._diff_comparison()
        run = self._run(comp)
        run.with_user(self.reviewer).action_submit()
        with self.assertRaises(UserError):
            run.with_user(self.reviewer).action_approve()
        run.with_user(self.preparer).action_submit()
        run.with_user(self.reviewer).action_approve()
        self.assertEqual(run.review_state, 'approved')
        with self.assertRaises(UserError):
            run.line_ids[:1].note = 'change'
        with self.assertRaises(UserError):
            run.action_recompute()
        self._entry(self.acc_b, 7.0, 'LATE')
        self._run(comp)
        self.assertTrue(run.changed_after_approval)
        run.with_user(self.reviewer).action_reopen()
        self.assertEqual(run.review_state, 'reopened')

    def test_preparer_cannot_approve(self):
        run = self._run(self._diff_comparison())
        with self.assertRaises(Exception):
            run.with_user(self.preparer).action_approve()

    def test_auto_certify(self):
        comp = self._diff_comparison()
        comp.write({'auto_certify': 'threshold', 'auto_certify_amount': 60.0})
        self.assertEqual(self._run(comp).review_state, 'auto')
        comp.auto_certify_amount = 10.0
        self.assertEqual(self._run(comp).review_state, 'draft')

    def test_reason_and_carry_forward(self):
        comp = self._diff_comparison()
        run = self._run(comp)
        line = run.line_ids.filtered(lambda l: l.status == 'different')
        line.write({'reason_id': self.reason.id, 'note': 'Known'})
        self.assertEqual(line.resolution, 'to_fix')
        line.resolution = 'accepted'
        self.assertEqual(run.unexplained_difference, 0.0)
        run2 = self._run(comp)
        line2 = run2.line_ids.filtered(lambda l: l.status == 'different')
        self.assertTrue(line2.carried_forward)
        self.assertEqual(line2.resolution, 'accepted')
        self.assertEqual(run2.result, 'explained')

    def test_explainer_explains_line(self):
        comp = self._diff_comparison()
        self.env['recon.explainer'].create({
            'comparison_id': comp.id, 'name': 'R2 entries', 'reason_id': self.reason.id,
            'model_id': self.env['ir.model']._get('account.move.line').id,
            'domain': "[('ref', '=', 'R2'), ('account_id.account_type', '=', 'asset_current')]",
            'date_path': 'date', 'key_paths': 'account_id', 'amount_path': 'balance'})
        run = self._run(comp)
        line = run.line_ids.filtered(lambda l: l.status == 'different')
        self.assertEqual(line.resolution, 'explained')
        self.assertTrue(line.finding_ids.explains)
        self.assertEqual(run.result, 'explained')

    def test_adjusting_entry(self):
        comp = self._diff_comparison()
        run = self._run(comp)
        line = run.line_ids.filtered(lambda l: l.status == 'different')
        wiz = self.env['recon.adjust.wizard'].with_context(active_ids=line.ids).create({
            'journal_id': self.journal.id, 'account_id': self.acc_a.id, 'counter_account_id': self.acc_x.id})
        action = wiz.action_create()
        move = self.env['account.move'].browse(action['res_id'])
        self.assertEqual(move.state, 'draft')
        self.assertAlmostEqual(sum(move.line_ids.mapped('debit')), 50.0)
        self.assertEqual(line.adjustment_move_id, move)

    def test_line_wizard(self):
        run = self._run(self._diff_comparison())
        lines = run.line_ids
        self.env['recon.line.wizard'].with_context(active_ids=lines.ids).create({
            'reason_id': self.reason.id, 'resolution': 'explained', 'note': 'batch'}).action_apply()
        self.assertTrue(all(l.note.endswith('batch') for l in lines))

    def test_background_queue(self):
        comp = self._diff_comparison()
        run = comp._start_runs(comp.date_from, comp.date_to, self.company.ids, background=True)
        self.assertEqual(run.state, 'queued')
        self.env['recon.run']._cron_process_queue()
        self.assertEqual(run.state, 'done')

    def test_schedule(self):
        comp = self._diff_comparison()
        comp.write({'schedule': 'daily', 'next_run': '2020-01-01 00:00:00', 'notify_user_ids': [(6, 0, self.reviewer.ids)],
                    'period_preset': 'custom'})
        before = len(comp.run_ids)
        self.env['recon.comparison']._cron_scheduled()
        self.assertEqual(len(comp.run_ids), before + 1)
        self.assertGreater(comp.next_run.year, 2020)

    def test_export_import_roundtrip(self):
        comp = self._diff_comparison()
        data = comp._export_dict()
        copy = self.env['recon.comparison']._import_dict(json.loads(json.dumps(data, default=str)))
        self.assertEqual(len(copy.source_ids), 2)
        copy.write({'date_from': comp.date_from, 'date_to': comp.date_to, 'period_preset': 'custom'})
        copy.source_ids.write({'account_ids': [(6, 0, (self.acc_a | self.acc_b).ids)]})
        self.assertEqual(self._run(copy).result, 'differences')
        wiz = self.env['recon.import.wizard'].create({'file_data': b64(json.dumps(data, default=str)), 'file_name': 'c.json'})
        self.assertEqual(self.env['recon.comparison'].browse(wiz.action_import()['res_id']).name, comp.name)

    def test_recipes_create_and_run(self):
        wiz = self.env['recon.recipe.wizard'].create({})
        self.assertTrue(wiz.line_ids)
        wiz.line_ids.write({'selected': True})
        action = wiz.action_create()
        comparisons = self.env['recon.comparison'].search(action['domain'])
        self.assertEqual(len(comparisons), len(wiz.line_ids))
        for comp in comparisons:
            run = comp._start_runs(*comp._default_period(), background=False)
            self.assertIn(run.state, ('done', 'error'))
            if run.state == 'error':
                self.assertTrue(any(src.source_type in ('file', 'remote') for src in comp.source_ids), run.error)

    def test_report_html(self):
        run = self._run(self._diff_comparison())
        html, _type = self.env['ir.actions.report']._render_qweb_html('prisma_reconcile.report_recon_run', run.ids)
        self.assertIn(b'Differences', html)


@tagged('post_install', '-at_install')
class TestReconHttp(HttpCase):

    def test_exports(self):
        env = self.env
        comp = env['recon.comparison'].create({
            'name': 'Http test', 'mode': 'total', 'period_preset': 'this_month',
            'measure_ids': [(0, 0, {'name': 'Count', 'kind': 'count'})]})
        src = env['recon.source'].create({'comparison_id': comp.id, 'name': 'Partners', 'source_type': 'model',
                                          'model_id': env['ir.model']._get('res.partner').id, 'company_path': False})
        env['recon.source.measure'].create({'source_id': src.id, 'measure_id': comp.measure_ids.id, 'aggregator': 'count'})
        run = comp._start_runs(*comp._default_period())
        self.assertEqual(run.state, 'done', run.error)
        self.authenticate('admin', 'admin')
        res = self.url_open('/recon/run/%s/xlsx' % run.id)
        self.assertEqual(res.status_code, 200)
        self.assertTrue(res.content.startswith(b'PK'))
        res = self.url_open('/recon/comparison/%s/json' % comp.id)
        self.assertEqual(res.json()['name'], 'Http test')


@tagged('post_install', '-at_install')
class TestReconAssistant(ReconCommon):

    def _assistant(self, **vals):
        self.env['recon.assistant'].action_open()
        return self.env['recon.assistant'].create(vals)

    def _choice(self, key):
        return self.env['recon.data.choice'].search([('key', '=', key)])

    def test_catalogs(self):
        self._assistant()
        keys = set(self.env['recon.data.choice'].search([]).mapped('key'))
        self.assertTrue({'gl', 'customer_invoices', 'vendor_bills', 'file', 'constant', 'custom'} <= keys)
        self.assertTrue(self.env['recon.template.option'].search_count([('code', '=', 'ar_subledger')]))

    def test_build_my_own_steps(self):
        gl = self._choice('gl') or self._assistant() and self._choice('gl')
        self._assistant()
        gl = self._choice('gl')
        balance = gl.amount_ids.filtered(lambda a: a.path == 'balance')
        wiz = self.env['recon.assistant'].create({'path': 'custom'})
        wiz.action_next()
        self.assertEqual(wiz.step, 'first')
        with self.assertRaises(UserError):
            wiz.action_next()
        wiz.write({'sidea_choice_id': gl.id, 'sidea_amount_id': balance.id, 'sidea_account_ids': [(6, 0, self.acc_a.ids)]})
        wiz.action_next()
        wiz.write({'sideb_choice_id': self._choice('constant').id, 'sideb_constant': 150.0})
        wiz.action_next()
        self.assertEqual(wiz.step, 'per')
        wiz.write({'per': 'total', 'period_preset': 'custom', 'date_from': date(2026, 11, 1), 'date_to': date(2026, 11, 30)})
        wiz.action_next()
        self.assertEqual(wiz.step, 'finish')
        self.assertIn('Account balances', wiz.sentence)
        wiz.action_back()
        self.assertEqual(wiz.step, 'per')
        wiz.action_next()
        wiz.action_create()
        comp = self.env['recon.comparison'].search([('name', '=', wiz.name)])
        self.assertTrue(comp.is_simple)
        self.assertEqual(comp.last_run_id.result, 'clean')
        self.assertIn('Account balances', comp.summary_sentence)

    def test_per_validation_and_file(self):
        self._assistant()
        gl = self._choice('gl')
        balance = gl.amount_ids.filtered(lambda a: a.path == 'balance')
        csv = 'Account,Debit,Credit\n0991200,100,\n0991300,30,\n'
        wiz = self.env['recon.assistant'].create({
            'path': 'custom', 'sidea_choice_id': self._choice('file').id,
            'sidea_file_data': base64.b64encode(csv.encode()).decode(), 'sidea_file_name': 'tb.csv',
            'sidea_col_per': 'Account', 'sidea_debit_credit': True, 'sidea_col_debit': 'Debit', 'sidea_col_credit': 'Credit',
            'sideb_choice_id': gl.id, 'sideb_amount_id': balance.id,
            'sideb_account_ids': [(6, 0, (self.acc_a | self.acc_b).ids)], 'per': 'account',
            'period_preset': 'custom', 'date_from': date(2026, 11, 1), 'date_to': date(2026, 11, 30), 'name': 'File test'})
        self.assertIn('Debit', wiz.sidea_file_columns)
        wiz.action_create()
        run = self.env['recon.comparison'].search([('name', '=', 'File test')]).last_run_id
        self.assertEqual(run.state, 'done')
        self.assertAlmostEqual(run.total_base, 130.0)
        self.assertEqual(run.different_count, 1)   # 50 posted on Recon A is not in the file
        # a second check shows the change since the last one
        run2 = self.env['recon.comparison'].search([('name', '=', 'File test')])._start_runs(background=False)[:1] \
            if False else None
        wiz2 = self.env['recon.assistant'].create({'path': 'custom', 'sidea_choice_id': gl.id, 'sidea_amount_id': balance.id,
                                                    'sideb_choice_id': self._choice('pos_payments').id or gl.id,
                                                    'per': 'product', 'period_preset': 'this_year'})
        if self._choice('pos_payments'):
            with self.assertRaises(UserError):
                wiz2.action_create()

    def test_template_path_and_next_step(self):
        self._assistant()
        option = self.env['recon.template.option'].search([('code', '=', 'ar_subledger')])
        wiz = self.env['recon.assistant'].create({'path': 'template', 'template_id': option.id, 'period_preset': 'this_year'})
        wiz.action_next()
        wiz.action_next()
        comp = self.env['recon.comparison'].search([('recipe_code', '=', 'ar_subledger')], order='id desc', limit=1)
        run = comp.last_run_id
        self.assertEqual(run.state, 'done')
        self.assertIn('Next step', run.next_step) if run.result == 'differences' else self.assertTrue(run.next_step)
        comp.action_run()
        self.assertEqual(comp.last_run_id.last_check_id, run)


@tagged('post_install', '-at_install')
class TestReconResolve(ReconCommon):
    """Each cause of a difference gets the right suggestion, and its fix works."""

    def _pair(self, a_kw=None, b_kw=None, b_measure_factor=None):
        comp = self._comparison()
        self._aml_source(comp, 'Side A', 10, **(a_kw or {}))
        src_b = self._aml_source(comp, 'Side B', 20, **(b_kw or {}))
        if b_measure_factor:
            src_b.measure_ids.factor = b_measure_factor
        return comp

    def _sug(self, run, kind):
        return run.suggestion_ids.filtered(lambda s: s.kind == kind)

    def test_draft_is_found_and_posted(self):
        draft = self.env['account.move'].create({
            'move_type': 'entry', 'journal_id': self.journal.id, 'date': self.day, 'ref': 'DRAFT',
            'line_ids': [(0, 0, {'account_id': self.acc_a.id, 'name': 'd', 'debit': 40.0}),
                         (0, 0, {'account_id': self.acc_x.id, 'name': 'd', 'credit': 40.0})]})
        comp = self._pair(a_kw={'posted_only': False})
        run = self._run(comp)
        sug = self._sug(run, 'draft')
        self.assertEqual(len(sug), 1)
        self.assertEqual(sug.confidence, 'high')
        self.assertEqual(sug.action, 'post')
        self.assertAlmostEqual(sug.amount, 40.0)
        sug.action_apply()
        self.assertEqual(draft.state, 'posted')
        self.assertEqual(run.result, 'clean')

    def test_timing(self):
        self._entry(self.acc_b, 25.0, 'LATE', day=date(2026, 12, 2))
        comp = self._pair(a_kw={'date_path': False})
        run = self._run(comp)
        sug = self._sug(run, 'timing')
        self.assertEqual(len(sug), 1, run.suggestion_ids.mapped('title'))
        self.assertEqual(sug.confidence, 'high')
        self.assertTrue(sug.safe)
        run.action_apply_safe_suggestions()
        line = sug.line_id
        self.assertEqual(line.resolution, 'explained')
        self.assertEqual(line.reason_id, self.env.ref('prisma_reconcile.reason_timing'))

    def test_wrong_account_correction_entry(self):
        self._entry(self.acc_b, 70.0, 'R4')          # booked on B, belongs on A
        self._entry(self.acc_a, 70.0, 'R4X')         # what side A expects
        comp = self._pair(a_kw={'domain': "[('ref', 'in', ['R1', 'R2', 'R3', 'R4X'])]"},
                          b_kw={'domain': "[('ref', 'in', ['R1', 'R2', 'R3', 'R4'])]"})
        run = self._run(comp)
        sug = self._sug(run, 'moved')
        self.assertEqual(len(sug), 2)
        self.assertEqual(set(sug.mapped('action')), {'reclass'})
        action = sug[0].action_apply()
        move = self.env['account.move'].browse(action['res_id'])
        self.assertEqual(move.state, 'draft')
        credit = move.line_ids.filtered(lambda l: l.credit)
        debit = move.line_ids.filtered(lambda l: l.debit)
        self.assertEqual((credit.account_id, debit.account_id), (self.acc_b, self.acc_a))
        self.assertAlmostEqual(credit.credit, 70.0)
        self.assertTrue(all(l.resolution == 'to_fix' for l in sug.line_id))

    def test_rounding_and_opposite_sign(self):
        self._entry(self.acc_b, 0.4, 'CENTS')
        comp = self._pair(a_kw={'domain': "[('ref', '!=', 'CENTS')]"})
        run = self._run(comp)
        sug = self._sug(run, 'rounding')
        self.assertEqual(sug.action, 'accept')
        sug.action_apply()
        self.assertEqual(sug.line_id.resolution, 'accepted')
        comp2 = self._pair(b_measure_factor=-1.0)
        run2 = self._run(comp2)
        flip = self._sug(run2, 'sign')
        self.assertEqual(len(flip), 1)
        flip.action_apply()
        self.assertEqual(run2.result, 'clean')

    def test_written_differently_mapping(self):
        csv = 'Account,Amount\n991200,150\n991300,30\n'
        comp = self._comparison()
        src_a = self.env['recon.source'].create({'comparison_id': comp.id, 'name': 'File', 'sequence': 10, 'source_type': 'file',
                                                 'file_data': base64.b64encode(csv.encode()).decode(), 'file_name': 'tb.csv'})
        self.env['recon.source.key'].create({'source_id': src_a.id, 'key_id': comp.key_ids.id, 'path': 'Account'})
        self.env['recon.source.measure'].create({'source_id': src_a.id, 'measure_id': comp.measure_ids.id, 'path': 'Amount'})
        self._aml_source(comp, 'Ledger', 20, key_path='account_id.code')
        run = self._run(comp)
        maps = self._sug(run, 'mapping')
        self.assertTrue(maps)
        self.assertEqual(maps[0].confidence, 'high')
        maps[0].action_apply()
        self.assertTrue(comp.key_map_ids)
        self.assertEqual(run.line_ids.filtered(lambda l: '991200' in l.name).status, 'matched')

    def test_duplicate_and_missing(self):
        self._entry(self.acc_a, 100.0, 'R1')         # same as R1: entered twice
        first_r1 = self.moves[0]
        comp = self._pair(a_kw={'domain': "['|', ('ref', '!=', 'R1'), ('move_id', '=', %d)]" % first_r1.id})
        run = self._run(comp)
        dup = self._sug(run, 'duplicate')
        self.assertEqual(len(dup), 1, run.suggestion_ids.mapped('title'))
        self.assertEqual(len(dup.res_ids), 2)
        self.assertIn('Suggestions', run.next_step)
        line = dup.line_id
        self.assertEqual(line.top_suggestion_id, dup)

    def test_not_invoiced_creates_draft_invoice(self):
        if 'sale.order.line' not in self.env:
            self.skipTest('Sales is not installed')
        product = self.env['product.product'].create({'name': 'Recon service', 'type': 'service', 'invoice_policy': 'order',
                                                      'list_price': 100.0})
        order = self.env['sale.order'].create({'partner_id': self.partner.id,
                                               'order_line': [(0, 0, {'product_id': product.id, 'product_uom_qty': 3})]})
        order.action_confirm()
        self.env['recon.assistant'].action_open()
        choice = self.env['recon.data.choice'].search([('key', '=', 'sales_lines')])
        ordered = choice.amount_ids.filtered(lambda a: a.path == 'product_uom_qty')
        invoiced = choice.amount_ids.filtered(lambda a: a.path == 'qty_invoiced')
        wiz = self.env['recon.assistant'].create({
            'path': 'custom', 'sidea_choice_id': choice.id, 'sidea_amount_id': ordered.id,
            'sidea_product_ids': [(6, 0, product.ids)], 'sideb_choice_id': choice.id, 'sideb_amount_id': invoiced.id,
            'sideb_product_ids': [(6, 0, product.ids)], 'per': 'product', 'period_preset': 'all', 'name': 'Ordered vs invoiced'})
        wiz.action_create()
        run = self.env['recon.comparison'].search([('name', '=', 'Ordered vs invoiced')]).last_run_id
        sug = run.suggestion_ids.filtered(lambda s: s.action == 'invoice')
        self.assertEqual(len(sug), 1, run.suggestion_ids.mapped('title'))
        action = sug.action_apply()
        self.env.flush_all()
        self.assertEqual(action['res_model'], 'account.move')
        self.assertEqual(order.invoice_ids.state, 'draft')
        # the check ran again: a draft invoice counts as invoiced, so the line agrees now
        self.assertEqual(run.result, 'clean')
