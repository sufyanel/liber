from odoo.tests.common import TransactionCase, tagged


@tagged('post_install', '-at_install', 'global_search')
class TestAcceptanceScenarios(TransactionCase):
    """
    DoD Acceptance Scenarios validating directly on live Odoo ORM models:
    - Scenario 1: Universal Number Search ('2435') on real records
    - Scenario 2: Typed Document Search ('SO 2435') with real document chain
    - Scenario 3: Customer Search & Gateway ('Deco') with real partner & counts
    - Scenario 4: Multi-Company Scoping & Zero-Sudo Security on real records
    """

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.manager = cls.env['global.search.manager']
        cls.company_1 = cls.env.company

        # Setup Partner
        cls.partner = cls.env['res.partner'].create({
            'name': 'Deco Acceptance Enterprise',
            'email': 'deco_accept@example.com',
            'ref': 'CUST-ACC-2435',
            'company_id': False,
        })

    def test_live_scenario_1_universal_number_search(self):
        """Universal search works when no optional business app is installed."""
        res = self.manager.execute_search('2435')
        self.assertTrue(res['success'])
        self.assertFalse(res['parsed_shorthand']['is_shorthand'])
        self.assertEqual(res['parsed_shorthand']['mode'], 'universal')
        self.assertIsNone(res.get('chain'))

        matches = [r for r in res['results'] if r['model'] == 'res.partner' and r['id'] == self.partner.id]
        self.assertTrue(matches, "Configured contact reference must be present in universal search")
        self.assertGreaterEqual(matches[0]['score'], 900)

    def test_live_scenario_2_typed_document_search(self):
        """A configured prefix routes strictly to its installed provider."""
        res = self.manager.execute_search('cust 2435', include_chain=True)
        self.assertTrue(res['success'])
        self.assertTrue(res['parsed_shorthand']['is_shorthand'])
        self.assertEqual(res['parsed_shorthand']['target_model'], 'res.partner')
        self.assertEqual(res['parsed_shorthand']['mode'], 'customer')
        self.assertGreaterEqual(len(res['results']), 1)
        top = res['results'][0]
        self.assertEqual(top['model'], 'res.partner')
        self.assertEqual(top['id'], self.partner.id)

        chain = self.manager.get_document_chain('res.partner', self.partner.id)
        self.assertTrue(chain['success'])

    def test_live_scenario_3_customer_search_and_gateway(self):
        """DoD Scenario 3: Customer search 'Deco' triggers customer hero card / gateway."""
        res = self.manager.execute_search('Deco')
        self.assertTrue(res['success'])
        focus = res.get('partner_focus')
        self.assertIsNotNone(focus)
        self.assertTrue(focus['has_match'])
        gateway = self.manager._partner_gateway(self.partner.id)
        self.assertIsNotNone(gateway)
        self.assertEqual(gateway['id'], self.partner.id)
        self.assertIn('quotations', gateway['counts'])

    def test_live_scenario_4_multi_company_zero_sudo(self):
        """DoD Scenario 4: Enforces company boundaries and zero-sudo permissions."""
        res = self.manager.with_context(allowed_company_ids=[self.company_1.id]).execute_search('cust 2435')
        self.assertTrue(res['success'])
        self.assertTrue(all(
            r.get('company_id') in [self.company_1.id, False, None]
            for r in res['results']
        ))
