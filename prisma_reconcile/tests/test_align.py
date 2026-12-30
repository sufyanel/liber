from odoo.tests import tagged

from .test_recon import ReconCommon, b64


@tagged('post_install', '-at_install')
class TestReconAlign(ReconCommon):
    """The records behind a difference are paired across both sides."""

    def _file_vs_ledger(self, csv_text, **comp_kw):
        comp = self._comparison(**comp_kw)
        src = self.env['recon.source'].create({
            'comparison_id': comp.id, 'name': 'Statement', 'sequence': 5, 'source_type': 'file',
            'file_data': b64(csv_text), 'file_name': 'statement.csv', 'date_path': 'Date',
            'reference_path': 'Ref', 'label_path': 'Ref'})
        self.env['recon.source.key'].create({'source_id': src.id, 'key_id': comp.key_ids.id, 'path': 'Account'})
        self.env['recon.source.measure'].create({'source_id': src.id, 'measure_id': comp.measure_ids.id, 'path': 'Amount'})
        self._aml_source(comp, 'Ledger', 20, key_path='account_id.code', reference_path='move_id.ref',
                         label_path='name')
        return comp

    def _by_ref(self, run, ref):
        return run.alignment_ids.filtered(lambda a: ref in a.item_ids.mapped('reference'))

    CSV = ('Account,Ref,Date,Amount\n'
           '0991200,R1,2026-11-15,100\n'
           '0991200,R2,2026-11-15,45\n'
           '0991300,R9,2026-11-20,12\n')

    def test_pairs_records_and_names_the_difference(self):
        run = self._run(self._file_vs_ledger(self.CSV))
        self.assertEqual(run.result, 'differences')
        same = self._by_ref(run, 'R1')
        self.assertEqual(same.state, 'auto')
        self.assertEqual(same.what_differs, 'nothing')
        differs = self._by_ref(run, 'R2')
        self.assertEqual(differs.state, 'proposed')
        self.assertEqual(differs.side, 'both')
        self.assertEqual(differs.confidence, 'high')
        self.assertAlmostEqual(differs.difference, 5.0)
        self.assertIn('45.00 vs 50.00', differs.what_differs)
        self.assertIn('same reference', differs.reasons)
        lonely = self._by_ref(run, 'R9')
        self.assertEqual((lonely.state, lonely.side), ('unpaired', 'a'))
        self.assertIn('only in A', lonely.what_differs)
        self.assertEqual(self._by_ref(run, 'R3').side, 'b')
        # The records explain each line to the cent.
        for line in run.line_ids.filtered('alignment_ids'):
            self.assertAlmostEqual(sum(line.alignment_ids.mapped('difference')), line.difference)
            self.assertTrue(line.record_summary)
        self.assertTrue(run.suggestion_ids.filtered(lambda s: s.kind == 'records'))

    def test_approve_reject_and_memory(self):
        comp = self._file_vs_ledger(self.CSV)
        run = self._run(comp)
        pair = self._by_ref(run, 'R2')
        pair.action_approve()
        self.assertEqual(pair.state, 'approved')
        self.assertEqual(comp.alignment_memory_count, 1)
        run2 = self._run(comp)
        again = self._by_ref(run2, 'R2')
        self.assertEqual(again.state, 'approved')
        self.assertTrue(again.remembered)
        again.action_reject()
        self.assertEqual(again.state, 'rejected')
        parts = self._by_ref(run2, 'R2') - again
        self.assertEqual(sorted(parts.mapped('side')), ['a', 'b'])
        self.assertEqual(set(parts.mapped('state')), {'unpaired'})
        run3 = self._run(comp)
        self.assertFalse(self._by_ref(run3, 'R2').filtered(lambda a: a.side == 'both'))

    def test_find_a_match_by_hand(self):
        run = self._run(self._file_vs_ledger(self.CSV))
        lonely = self._by_ref(run, 'R9')
        action = lonely.action_choose()
        wizard = self.env['recon.align.choose'].browse(action['res_id'])
        r3 = wizard.candidate_ids.filtered(lambda c: c.reference == 'R3')
        self.assertTrue(r3)
        r3.action_pick()
        joined = self._by_ref(run, 'R9')
        self.assertEqual(joined.state, 'approved')
        self.assertEqual(joined.side, 'both')
        self.assertIn('R3', joined.item_ids.mapped('reference'))

    def test_search_everywhere_and_approve_likely(self):
        run = self._run(self._file_vs_ledger(self.CSV))
        lonely = self._by_ref(run, 'R9')
        wizard = self.env['recon.align.choose'].browse(lonely.action_choose()['res_id'])
        self.assertNotIn('R2', wizard.candidate_ids.mapped('reference'))
        wizard.action_search_everywhere()
        self.assertIn('R2', wizard.candidate_ids.mapped('reference'))
        run.action_approve_likely_pairs()
        self.assertEqual(self._by_ref(run, 'R2').state, 'approved')

    def test_one_payment_for_several_invoices(self):
        self._entry(self.acc_b, 20.0, 'R4')
        self._entry(self.acc_b, 15.0, 'R5')
        csv = ('Account,Ref,Date,Amount\n'
               '0991200,R1,2026-11-15,100\n0991200,R2,2026-11-15,50\n'
               '0991300,R3,2026-11-15,30\n0991300,PAY-77,2026-11-16,35\n0991300,EXTRA,2026-11-17,4\n')
        run = self._run(self._file_vs_ledger(csv))
        payment = self._by_ref(run, 'PAY-77')
        self.assertEqual(payment.kind, 'one_many')
        self.assertEqual(set(payment.b_item_ids.mapped('reference')), {'R4', 'R5'})
        self.assertAlmostEqual(payment.difference, 0.0)
        self.assertEqual(self._by_ref(run, 'EXTRA').side, 'a')

    def test_file_total_against_its_records(self):
        csv = 'Account,Ref,Date,Amount\n0991200,,2026-11-30,140\n0991300,,2026-11-30,30\n'
        run = self._run(self._file_vs_ledger(csv))
        total = run.alignment_ids.filtered(lambda a: a.kind == 'one_many')
        self.assertEqual(len(total), 1)
        self.assertEqual(len(total.b_item_ids), 2)
        self.assertAlmostEqual(total.difference, 10.0)

    def test_open_records_and_switch_off(self):
        comp = self._file_vs_ledger(self.CSV)
        run = self._run(comp)
        action = self._by_ref(run, 'R3').action_open_records()
        self.assertEqual(action['res_model'], 'account.move.line')
        line_action = run.line_ids.filtered('alignment_ids')[:1].action_open_alignments()
        self.assertEqual(line_action['res_model'], 'recon.alignment')
        comp.align_mode = 'off'
        self.assertFalse(self._run(comp).alignment_ids)

    def test_reconcile_in_odoo(self):
        receivable = self.env['account.account'].create({'name': 'Recon AR', 'code': '0991400',
                                                         'account_type': 'asset_receivable', 'reconcile': True})
        moves = self.env['account.move']
        for ref, amount, day in (('INV-1', 80.0, 1), ('PAY-1', -80.0, 29)):
            moves |= self.env['account.move'].create({
                'move_type': 'entry', 'journal_id': self.journal.id, 'date': self.day.replace(day=day), 'ref': ref,
                'line_ids': [(0, 0, {'account_id': receivable.id, 'name': ref, 'balance': amount, 'partner_id': self.partner.id}),
                             (0, 0, {'account_id': self.acc_x.id, 'name': ref, 'balance': -amount})]})
        moves.action_post()
        comp = self._comparison(mode='match')
        for name, seq, sign in (('Invoices', 10, "[('balance', '>', 0)]"), ('Payments', 20, "[('balance', '<', 0)]")):
            src = self._aml_source(comp, name, seq, key_path=False, account_ids=[(6, 0, receivable.ids)],
                                   reference_path='move_id.ref', label_path='name', domain=sign)
            if seq == 20:
                src.measure_ids.factor = -1.0
        # A rule that wants the same week: the payment came four weeks later, so both stay open.
        self.env['recon.match.rule'].create({'comparison_id': comp.id, 'name': 'Same week', 'use_key': True,
                                             'group_mode': 'one_one', 'date_window': 3})
        run = self._run(comp)
        self.assertEqual(run.result, 'differences', run.line_ids.mapped('status'))
        pair = run.alignment_ids.filtered(lambda a: a.side == 'both')
        self.assertEqual(len(pair), 1, run.alignment_ids.mapped(lambda a: (a.state, a.what_differs)))
        self.assertIn('date 28 days later', pair.what_differs)
        self.assertTrue(pair.can_reconcile)
        pair.action_reconcile()
        self.assertTrue(all(moves.line_ids.filtered(lambda l: l.account_id == receivable).mapped('reconciled')))

    def test_split_records_and_typing_slips(self):
        self._entry(self.acc_b, 12.34, 'R6')
        csv = ('Account,Ref,Date,Amount\n'
               '0991200,R1,2026-11-15,10\n'
               '0991200,R2,2026-11-15,30\n0991200,R2,2026-11-15,20\n'
               '0991300,R3,2026-11-15,30\n0991300,R6,2026-11-15,12.43\n')
        run = self._run(self._file_vs_ledger(csv))
        split = self._by_ref(run, 'R2')
        self.assertEqual((split.kind, split.state), ('many_one', 'auto'))
        self.assertEqual(len(split.a_item_ids), 2)
        self.assertIn('misplaced decimal point', self._by_ref(run, 'R1').what_differs)
        self.assertIn('two digits swapped', self._by_ref(run, 'R6').what_differs)
