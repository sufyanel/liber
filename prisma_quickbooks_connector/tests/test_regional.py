from odoo import models
from odoo.tests import tagged

from .common import QboCase


@tagged('post_install', '-at_install')
class TestTaxIdUs(QboCase):

    def test_us_customer_keeps_the_tax_id_in_the_notes(self):
        self.partner.vat = 'US-99'
        self.env['qbo.export'].ensure_partner(self.connection, self.partner, 'Customer')
        row = self.qbo('Customer', self.partner)
        self.assertNotIn('PrimaryTaxIdentifier', row)
        self.assertIn('US-99', row['Notes'])


@tagged('post_install', '-at_install')
class TestTaxIdUk(QboCase):
    COUNTRY = 'GB'

    def test_customer_tax_reg_number(self):
        self.partner.with_context(no_vat_validation=True).vat = 'GB123456789'
        self.env['qbo.export'].ensure_partner(self.connection, self.partner, 'Customer')
        row = self.qbo('Customer', self.partner)
        self.assertEqual(row['PrimaryTaxIdentifier'], 'GB123456789')
        self.assertNotIn('GSTIN', row)

    def test_notes_when_asked(self):
        self.connection.send_tax_id = 'notes'
        self.partner.with_context(no_vat_validation=True).vat = 'GB123456789'
        self.env['qbo.export'].ensure_partner(self.connection, self.partner, 'Customer')
        row = self.qbo('Customer', self.partner)
        self.assertNotIn('PrimaryTaxIdentifier', row)
        self.assertIn('GB123456789', row['Notes'])

    def test_read_back_from_quickbooks(self):
        self.connection.dir_customers = 'both'
        data = self.fake.add_customer('Brit Ltd', email='hello@brit.example', PrimaryTaxIdentifier='GB987654321')
        partner, _note = self.env['qbo.import']._apply_partner(self.connection, 'Customer', data)
        self.assertEqual(partner.vat, 'GB987654321')


@tagged('post_install', '-at_install')
class TestIndia(QboCase):
    COUNTRY = 'IN'

    def test_gstin_and_registration_type(self):
        self.partner.with_context(no_vat_validation=True).write({'vat': '27AAPFU0939F1ZV',
                                                                 'country_id': self.env.ref('base.in').id})
        self.env['qbo.export'].ensure_partner(self.connection, self.partner, 'Customer')
        row = self.qbo('Customer', self.partner)
        self.assertEqual(row['GSTIN'], '27AAPFU0939F1ZV')
        self.assertEqual(row['GSTRegistrationType'], 'GST_REG_REG')

    def test_consumer_and_overseas(self):
        consumer = self.env['res.partner'].create({'name': 'Ravi', 'country_id': self.env.ref('base.in').id})
        abroad = self.env['res.partner'].create({'name': 'Overseas Ltd', 'country_id': self.env.ref('base.de').id})
        self.env['qbo.export'].ensure_partner(self.connection, consumer, 'Customer')
        self.env['qbo.export'].ensure_partner(self.connection, abroad, 'Customer')
        self.assertEqual(self.qbo('Customer', consumer)['GSTRegistrationType'], 'CONSUMER')
        self.assertEqual(self.qbo('Customer', abroad)['GSTRegistrationType'], 'OVERSEAS')

    def test_type_chosen_on_the_contact(self):
        sez = self.env['res.partner'].create({'name': 'Zone Unit', 'qbo_gst_type': 'SEZ',
                                              'country_id': self.env.ref('base.in').id})
        self.env['qbo.export'].ensure_partner(self.connection, sez, 'Customer')
        self.assertEqual(self.qbo('Customer', sez)['GSTRegistrationType'], 'SEZ')


@tagged('post_install', '-at_install')
class TestFrance(QboCase):
    COUNTRY = 'FR'

    def location(self, country):
        partner = self.env['res.partner'].create({'name': f'Client {country}',
                                                  'country_id': self.env.ref(f'base.{country}').id})
        payload = self.env['qbo.export']._fr_location(self.connection, partner)
        return payload

    def test_locations(self):
        self.assertEqual(self.location('fr'), 'WithinFrance')
        self.assertEqual(self.location('re'), 'FranceOverseas')
        self.assertEqual(self.location('de'), 'OutsideFranceWithEU')
        self.assertEqual(self.location('us'), 'OutsideEU')

    def test_off(self):
        self.connection.fr_location = 'off'
        self.assertIsNone(self.location('fr'))

    def test_only_for_french_companies(self):
        self.connection.qbo_country = 'GB'
        self.assertIsNone(self.location('fr'))


@tagged('post_install', '-at_install')
class TestFeatureSwitches(QboCase):

    def test_menus_follow_the_switches(self):
        Config = self.env['qbo.config']
        self.assertTrue(Config.feature('reports') and Config.feature('technical'))
        log = self.env.ref('prisma_quickbooks_connector.menu_qbo_api_log')
        tieout = self.env.ref('prisma_quickbooks_connector.menu_qbo_tieout')
        self.env['res.config.settings'].create({'group_qbo_feature_technical': False,
                                                'group_qbo_feature_reports': False}).execute()
        visible = self.env['ir.ui.menu']._visible_menu_ids()
        self.assertNotIn(log.id, visible)
        self.assertNotIn(tieout.id, visible)
        self.connection.invalidate_recordset(['feature_reports'])
        self.assertFalse(self.connection.feature_reports)


@tagged('post_install', '-at_install')
class TestDescriptions(QboCase):

    def test_every_field_is_described(self):
        missing = []
        for model in self.env.values():
            for name, field in model._fields.items():
                if (getattr(field, '_module', None) == 'prisma_quickbooks_connector'
                        and name not in models.MAGIC_COLUMNS and not field.related and not field.help):
                    missing.append(f'{model._name}.{name}')
        self.assertFalse(sorted(set(missing)), 'fields without a description')
