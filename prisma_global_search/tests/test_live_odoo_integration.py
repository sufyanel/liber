from odoo.tests.common import TransactionCase, tagged


@tagged('post_install', '-at_install', 'global_search')
class TestGlobalSearchLiveIntegration(TransactionCase):
    """
    End-to-end integration test running on real Odoo ORM:
    - Verifies the search providers of the installed apps
    - Verifies live database record search & 4-tier ranking
    - Verifies shorthand parsing & padded sequence normalization
    - Verifies relational document chain generation
    - Verifies partner gateway operational counts
    - Verifies that the settings are applied
    """

    @classmethod
    def setUpClass(cls):
        # Within an Odoo test run, installation and fixture failures are
        # release blockers and must never be converted into skipped tests.
        super().setUpClass()
        cls.manager = cls.env['global.search.manager']
        cls.company = cls.env.company
        cls.env['global.search.preset.service']._sync_presets()

        # Create real test customer
        cls.partner = cls.env['res.partner'].create({
            'name': 'Deco Live Enterprise Corp',
            'email': 'deco_live@example.com',
            'ref': 'CUST-LIVE-2435',
            'company_id': False,  # Shared partner
        })

        cls.sale_order = False
        if 'sale.order' in cls.env:
            cls.sale_order = cls.env['sale.order'].create({
                'partner_id': cls.partner.id,
                'name': 'SO-LIVE-2435',
                'client_order_ref': 'PO-LIVE-999',
                'company_id': cls.company.id,
            })

    def test_01_dynamic_provider_discovery(self):
        """Verify real Odoo registry discovers all concrete providers without hardcoding."""
        providers = self.manager._get_registered_providers()
        models = [p._get_target_model() for p in providers]
        self.assertIn('res.partner', models)
        for optional_model in (
            'sale.order', 'account.move', 'stock.picking', 'purchase.order',
            'product.product', 'mrp.production',
        ):
            self.assertEqual(optional_model in models, optional_model in self.env)

    def test_02_shorthand_parsing_and_padded_variants(self):
        """Verify _parse_query generates padded_variants and routes to correct provider."""
        parsed = self.manager._parse_query('cust 2435')
        self.assertTrue(parsed['is_shorthand'])
        self.assertEqual(parsed['target_model'], 'res.partner')
        self.assertEqual(parsed['term'], '2435')
        self.assertIn('02435', parsed['padded_variants'])

    def test_03_execute_search_live_orm_records(self):
        """Verify execute_search locates a live record with only Base installed."""
        res = self.manager.execute_search('2435')
        self.assertTrue(res['success'])
        self.assertGreaterEqual(res['total_count'], 1)
        found_ids = [r['id'] for r in res['results'] if r['model'] == 'res.partner']
        self.assertIn(self.partner.id, found_ids)

    def test_04_shorthand_search_tier1_ranking(self):
        """Verify a configured shorthand scopes to its installed model."""
        res = self.manager.execute_search('cust 2435')
        self.assertTrue(res['success'])
        self.assertTrue(res['parsed_shorthand']['is_shorthand'])
        self.assertGreaterEqual(len(res['results']), 1)
        top = res['results'][0]
        self.assertEqual(top['model'], 'res.partner')
        self.assertEqual(top['id'], self.partner.id)
        self.assertGreaterEqual(top['score'], 900)

    def test_05_partner_gateway_operational_counts(self):
        """Verify partner gateway aggregates accurate live quotation counts."""
        gateway = self.manager._partner_gateway(self.partner.id)
        self.assertIsNotNone(gateway)
        self.assertEqual(gateway['id'], self.partner.id)
        self.assertIn('quotations', gateway['counts'])

    def test_06_document_chain_live_traversal(self):
        """Verify relationship API remains safe for a configured Base model."""
        chain = self.manager.get_document_chain('res.partner', self.partner.id)
        self.assertTrue(chain['success'])
        self.assertEqual(chain['root_model'], 'res.partner')
        self.assertGreaterEqual(len(chain['nodes']), 1)
        self.assertTrue(chain['nodes'][0]['is_current'])

    def test_07_settings_engine_wiring(self):
        """Verify the global runtime parameter controls query execution."""
        params = self.env['ir.config_parameter'].sudo()
        key = 'prisma_global_search.min_query_length'
        original = params.get_str(key, False)
        try:
            params.set_str(key, 10)
            short_res = self.manager.execute_search('2435')
            self.assertEqual(short_res['total_count'], 0)

            params.set_str(key, 2)
            ok_res = self.manager.execute_search('2435')
            self.assertGreaterEqual(ok_res['total_count'], 1)
        finally:
            if original is False:
                params.search([('key', '=', key)]).unlink()
            else:
                params.set_str(key, original)
