"""How results look, the search indexes, and the fast form of common words."""
from datetime import timedelta
from unittest.mock import Mock, patch

import psycopg2

from odoo import fields
from odoo.tests import TransactionCase, tagged
from odoo.tools import SQL
from odoo.tools.sql import make_index_name

from odoo.addons.base.models.ir_cron import IrCron as BaseCron
from odoo.addons.prisma_global_search.hooks import uninstall_hook
from odoo.addons.prisma_global_search.models import (
    configured_provider,
    presentation,
    search_indexes,
    search_text,
)


@tagged("post_install", "-at_install")
class TestPresentation(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.manager = cls.env["global.search.manager"]
        cls.providers = cls.env["global.search.provider.config"].with_context(active_test=False)

    def test_no_provider_shows_the_placeholder_cube(self):
        self.env["global.search.preset.service"]._sync_app_icons()
        for provider in self.providers.search([]):
            icon = presentation.app_icon(self.env, provider.model_name, provider.module_icon)
            self.assertFalse(icon and presentation.is_generic_icon(icon), provider.model_name)

    def test_records_use_the_icon_of_their_app(self):
        expected = {
            "project.task": "/project/static/description/icon.png",
            "crm.team": "/crm/static/description/icon.png",
            "res.partner": "/contacts/static/description/icon.png",
        }
        for model, icon in expected.items():
            module = icon.split("/")[1]
            if model in self.env and module in self.env.registry._init_modules:
                self.assertEqual(presentation.guess_app_icon(self.env, model), icon)

    def test_analytic_accounts_borrow_an_app_icon(self):
        with patch.object(presentation, "_module_icon", lambda env, name: name == "project" and "project icon"):
            self.assertEqual(
                presentation.guess_app_icon(self.env, "res.partner"), False)
            if "account.analytic.account" in self.env:
                self.assertEqual(
                    presentation.guess_app_icon(self.env, "account.analytic.account"), "project icon")

    def test_an_icon_set_by_an_administrator_is_kept(self):
        provider = self.providers.search([("model_name", "=", "res.partner")], limit=1)
        provider.module_icon = "/web/static/img/custom.png"
        self.env["global.search.preset.service"]._sync_app_icons()
        self.assertEqual(provider.module_icon, "/web/static/img/custom.png")
        self.assertEqual(presentation.app_icon(self.env, "res.partner"), "/web/static/img/custom.png")

    def test_overdue_is_only_for_unpaid_invoices(self):
        if "account.move" not in self.env:
            return
        yesterday = fields.Date.today() - timedelta(days=1)
        Move = self.env["account.move"]
        for move_type, payment, tone in (
            ("out_invoice", "not_paid", "danger"), ("out_invoice", "paid", "success"),
            ("out_refund", "not_paid", "muted"),
        ):
            move = Move.new({
                "move_type": move_type, "payment_state": payment, "invoice_date_due": yesterday})
            self.assertEqual(presentation.status(move, "posted", "Posted")[1], tone, (move_type, payment))

    def test_quotations_and_orders_are_told_apart(self):
        if "sale.order" not in self.env:
            return
        Order = self.env["sale.order"]
        self.assertEqual(presentation.document_type(Order.new({"state": "draft"}), ""), "Quotation")
        self.assertEqual(presentation.document_type(Order.new({"state": "sale"}), ""), "Sales Order")

    def test_statuses_use_the_labels_of_odoo(self):
        if "sale.order" not in self.env:
            return
        order = self.env["sale.order"].new({"invoice_status": "to invoice"})
        self.assertEqual(presentation.selection_label(order, "invoice_status"), "To Invoice")
        if "delivery_status" in order._fields:
            order.delivery_status = "full"
            self.assertEqual(presentation.selection_label(order, "delivery_status"), "Fully Delivered")

    def _create_missing_indexes(self):
        """What the job does, inside the transaction of the test."""
        missing, unused = search_indexes.index_changes(self.env)
        for name in unused:
            self.env.cr.execute(SQL("DROP INDEX %s", SQL.identifier(name)))
        for name, definition in missing.items():
            self.env.cr.execute(SQL("CREATE INDEX %s ON %s", SQL.identifier(name), definition))

    def _has_trigram(self):
        self.env.cr.execute("SELECT 1 FROM pg_extension WHERE extname = 'pg_trgm'")
        return bool(self.env.cr.fetchone())

    def test_missing_indexes_are_found(self):
        """An app installed after this module brings columns without an index."""
        if not self._has_trigram():
            return
        self._create_missing_indexes()
        self.assertEqual(search_indexes.index_changes(self.env), ({}, []))
        own = sorted(name for name in search_indexes._valid_indexes(self.env.cr) if search_indexes.OWN_INDEX.match(name))
        self.assertIn(search_indexes.NOTE_INDEX, own)
        for name in (own[0], search_indexes.NOTE_INDEX):
            self.env.cr.execute(SQL("DROP INDEX %s", SQL.identifier(name)))
        self.assertEqual(set(search_indexes.index_changes(self.env)[0]), {own[0], search_indexes.NOTE_INDEX})

    def test_unused_indexes_are_dropped(self):
        if not self._has_trigram():
            return
        self._create_missing_indexes()
        name = "enterprise_search_0123456789_trgm_idx"
        self.env.cr.execute(SQL("CREATE INDEX %s ON res_partner (id)", SQL.identifier(name)))
        self.assertEqual(search_indexes.index_changes(self.env), ({}, [name]))

    def test_indexes_of_odoo_that_never_came_are_created(self):
        """Without pg_trgm at the time, Odoo leaves its own text indexes out for good."""
        if not self._has_trigram() or "sale.order" not in self.env:
            return
        self._create_missing_indexes()
        cr = self.env.cr
        for table, column in (("sale_order", "name"), ("product_template", "name")):
            name = make_index_name(table, column)
            cr.execute("SELECT indexdef FROM pg_indexes WHERE indexname = %s", [name])
            before = cr.fetchone()
            if not before:
                continue
            cr.execute(SQL("DROP INDEX %s", SQL.identifier(name)))
            self._create_missing_indexes()
            cr.execute("SELECT indexdef FROM pg_indexes WHERE indexname = %s", [name])
            self.assertEqual(cr.fetchone(), before)

    def test_index_on_another_expression_is_not_enough(self):
        """Odoo keeps an index that was built before unaccent() was enabled."""
        if not self._has_trigram() or "sale.order" not in self.env:
            return
        if not search_indexes._is_unaccent_indexable(self.env):
            self.skipTest("unaccent is not enabled")
        self._create_missing_indexes()
        cr = self.env.cr
        name = make_index_name("sale_order", "name")
        cr.execute(SQL("DROP INDEX %s", SQL.identifier(name)))
        cr.execute(SQL("CREATE INDEX %s ON sale_order USING gin (name gin_trgm_ops)", SQL.identifier(name)))
        missing, unused = search_indexes.index_changes(self.env)
        self.assertEqual(len(missing), 1)
        self.assertFalse(unused)
        self.assertIn("unaccent", next(iter(missing.values()))._sql_tuple[0])
        self._create_missing_indexes()
        self.assertEqual(search_indexes.index_changes(self.env), ({}, []))

    def test_phone_indexes_match_how_odoo_searches(self):
        field = self.env["res.partner"]._fields["phone"]
        self.assertNotIn("unaccent", search_indexes._searched_expression(self.env, field)._sql_tuple[0])

    def test_discovered_areas_are_indexed_when_large(self):
        targets = search_indexes._trigram_index_targets
        with patch.object(search_indexes, "_large_tables", lambda cr: set()):
            few = set(targets(self.env))
        tables = {self.env[model]._table for model in self.env["global.search.provider.config"].search([
            ("preset_key", "like", "auto_%")]).mapped("model_name") if model in self.env}
        with patch.object(search_indexes, "_large_tables", lambda cr: tables):
            many = set(targets(self.env))
        self.assertLess(few, many)

    def test_indexes_are_built_after_the_job(self):
        """Inside the job a build would wait for the transaction that locks the job:
        it runs once Odoo commits the job, and this module commits nothing."""
        steps = []
        hooks = []
        cron_cr = Mock(dbname="library", commit=lambda: steps.append("commit"))
        cron_cr.connection.rollback = lambda: steps.append("rollback")
        cron_cr.postcommit.add = hooks.append

        def job(*args):
            steps.append("job")
            search_indexes.queue_changes(({"index": "definition"}, []))

        with (
            patch.object(BaseCron, "_process_job", job),
            patch.object(search_indexes, "build_indexes", lambda *args: steps.append(args)),
        ):
            self.env.registry["ir.cron"]._process_job(None, cron_cr, {})
            self.assertEqual(steps, ["job"])
            self.assertEqual(len(hooks), 1)
            hooks[0]()
        self.assertEqual(steps, ["job", ("library", {"index": "definition"}, [])])
        self.assertIsNone(search_indexes.take_changes())

    def test_index_build_failure_after_the_job_is_logged(self):
        hooks = []
        cron_cr = Mock(dbname="library")
        cron_cr.postcommit.add = hooks.append

        def job(*args):
            search_indexes.queue_changes(({"index": "definition"}, []))

        def fail(*args):
            raise psycopg2.errors.LockNotAvailable()

        with (
            patch.object(BaseCron, "_process_job", job),
            patch.object(search_indexes, "build_indexes", fail),
            self.assertLogs("odoo.addons.prisma_global_search.models.ir_cron", "WARNING"),
        ):
            self.env.registry["ir.cron"]._process_job(None, cron_cr, {})
            hooks[0]()

    def test_changing_what_is_searched_runs_the_job(self):
        cron = self.env.ref("prisma_global_search.ir_cron_enterprise_search_sync_presets")
        Trigger = self.env["ir.cron.trigger"].search([("cron_id", "=", cron.id)])
        self.env.cr.precommit.data.pop("enterprise_search_sync", None)
        provider = self.env["global.search.provider.config"].search([("model_name", "=", "res.partner")])
        provider.field_ids[:2].write({"weight": 42})
        provider.sequence += 1
        self.assertEqual(len(Trigger.search([("cron_id", "=", cron.id)]) - Trigger), 1)

    def test_uninstalling_leaves_no_settings(self):
        params = self.env["ir.config_parameter"].sudo()
        self.assertTrue(params.search([("key", "=like", "prisma_global_search.%")]))
        params.create({"key": "prisma_global_search_other", "value": "1"})
        with patch("odoo.addons.prisma_global_search.hooks.drop_indexes"):
            uninstall_hook(self.env)
        self.assertEqual(
            params.search([("key", "=like", "prisma_global_search%")]).mapped("key"),
            ["prisma_global_search_other"])

    def test_a_label_for_new_records(self):
        if "account.move" not in self.env:
            return
        manager = self.env["global.search.manager"]

        def created(query):
            return manager.execute_search(query)["results"][0]["create_label"]

        self.assertEqual(created("inv+"), "New Customer Invoice")
        self.env["global.search.provider.config"].search(
            [("model_name", "=", "account.move")]).quick_create_label = "Invoice a customer"
        self.assertEqual(created("inv+"), "Invoice a customer")
        self.assertEqual(created("bill+"), "New Vendor Bill")

    def test_texts_of_another_table_find_the_same_products(self):
        if "product.product" not in self.env:
            return
        products = self.env["product.product"].create([
            {"name": "Zorb Lamp", "default_code": "QX-1"}, {"name": "Lamp", "default_code": "ZORB-2"},
            {"name": "Lamp", "barcode": "9780zorb1"}, {"name": "Zorb Chair"}, {"name": "Lamp"}])
        products[3].product_tmpl_id.active = False
        for model_name, wanted in (
            ("product.product", products[:3]), ("product.template", products[:3].product_tmpl_id)):
            provider = next(
                item for item in self.manager._get_registered_providers()
                if item._get_target_model() == model_name)
            for limit in (0, 3000):
                with patch.object(configured_provider, "RELATED_LOOKUP_LIMIT", limit):
                    request = self.manager._build_request(
                        search_text.parse_syntax("zorb", fields.Date.today()), self.env.companies.ids)
                    self.assertEqual(set(provider.fetch(request, 40).records.ids), set(wanted.ids))

    def test_common_words_find_the_same_documents(self):
        """The faster query for words that many contacts share is only faster."""
        if "sale.order" not in self.env:
            return
        partners = self.env["res.partner"].create([
            {"name": name} for name in ("Zorb Quux Ltd", "Zorb Quux", "Zorb Only", "Plain")])
        orders = self.env["sale.order"].create([
            {"partner_id": partners[index].id, "client_order_ref": reference}
            for index, reference in (
                (0, "x"), (1, "x"), (1, "some ltd"), (2, "quux 1"), (2, "quux ltd"), (2, "n"),
                (3, "zorb quux"), (3, "zorb"), (3, "zorb quux ltd"))])
        expected = {
            "zorb quux": [0, 1, 2, 3, 4, 6, 8], "zorb -ltd": [1, 3, 5, 6, 7], "zorb quux -ltd": [1, 3, 6],
        }
        provider = next(
            item for item in self.manager._get_registered_providers()
            if item._get_target_model() == "sale.order")
        for limit in (0, 3000):
            with patch.object(configured_provider, "RELATED_LOOKUP_LIMIT", limit):
                for query, indexes in expected.items():
                    request = self.manager._build_request(
                        search_text.parse_syntax(query, fields.Date.today()), self.env.companies.ids)
                    hits = provider.fetch(request, 40)
                    self.assertEqual(
                        hits.records.ids and set(hits.records.ids), {orders[i].id for i in indexes}, (limit, query))
                    self.assertEqual(hits.count, len(indexes))

    def test_a_document_is_named_even_when_others_quote_its_number(self):
        def hit(reference, model="sale.order", match="exact"):
            return {"model": model, "reference": reference, "match_type": match}

        single = self.manager._is_single_exact_document
        order, invoice = hit("S00025"), hit("INV/2026/00010", "account.move")
        self.assertTrue(single([order, invoice], {"term": "s-00025"}))
        self.assertFalse(single([order, hit("S00025", "x.other")], {"term": "S00025"}))
        self.assertFalse(single([invoice, order], {"term": "PO-77"}))
