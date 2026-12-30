import re
from datetime import timedelta

from lxml import etree

from odoo import Command, fields
from odoo.exceptions import AccessError, ValidationError
from odoo.tests import TransactionCase, new_test_user, tagged
from odoo.tools import file_open

LOGGER = "odoo.addons.prisma_global_search.models.rule_config"


@tagged("post_install", "-at_install")
class TestOverdueWork(TransactionCase):
    """Tiles for tasks, helpdesk tickets, maintenance requests and activities."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.now = fields.Datetime.now()
        cls.today = fields.Date.context_today(cls.env.user)
        cls.Rule = cls.env["global.search.rule.config"]
        cls.service = cls.env["global.search.rule.service"]

    def user(self, login, groups="base.group_user"):
        return new_test_user(self.env, "overdue.%s" % login, ",".join({"base.group_user", *groups.split(",")}))

    def boss_and_worker(self, groups="base.group_user"):
        if "hr.employee" not in self.env:
            self.skipTest("Employees is needed")
        boss, worker = self.user("boss", groups), self.user("worker", groups)
        manager = self.env["hr.employee"].create({"name": "Boss", "user_id": boss.id})
        self.env["hr.employee"].create({"name": "Worker", "user_id": worker.id, "parent_id": manager.id})
        return boss, worker

    def tile(self, key, user, scope):
        rule = self.Rule.search([("key", "=", key), ("kind", "=", "attention")])
        self.assertTrue(rule, key)
        self.env.flush_all()
        with self.assertNoLogs(LOGGER, "WARNING"):
            alerts = self.service.with_user(user)._attention_alerts(scope)
        return next((alert for alert in alerts if alert["id"] == "configured_rule_%s" % rule.id), None)

    def assertTile(self, key, user, scope, records):
        """The tile counts exactly what its list opens, among them these new records."""
        tile = self.tile(key, user, scope)
        self.assertTrue(tile, (key, scope))
        self.assertEqual(tile["section"], "operations")
        action = tile["action"]
        found = self.env[action["res_model"]].with_user(user).search(action["domain"])
        self.assertEqual(tile["count"], len(found), (key, scope))
        self.assertTrue(records <= found.with_env(records.env), (key, scope))
        self.assertTrue(action["views"][0][0], "a list of its own")
        view = etree.fromstring(
            self.env[action["res_model"]].with_user(user).get_view(action["views"][0][0], "list")["arch"])
        self.assertNotIn("default_group_by", view.attrib, "oldest first, not in groups")
        date = view.get("default_order").split(",")[0]
        self.assertNotEqual(view.find("field[@name='%s']" % date).get("optional"), "hide", date)
        return tile, found

    def assertTyped(self, query, user, record):
        response = self.env["global.search.manager"].with_user(user).execute_search(query, limit=100)
        self.assertTrue(response["parsed_shorthand"].get("is_intent"), query)
        self.assertEqual({row["model"] for row in response["results"]}, {record._name})

    def need(self, model_name):
        if model_name not in self.env:
            self.skipTest("%s is not installed" % model_name)
        return self.env[model_name]

    def test_tasks(self):
        Task = self.need("project.task")
        boss, worker = self.boss_and_worker("project.group_project_user")
        project = self.env["project.project"].create({"name": "Overdue", "privacy_visibility": "employees"})

        def task(users, days, **values):
            return Task.create({
                "name": "Overdue work", "project_id": project.id, "date_deadline": self.now - timedelta(days=days),
                "user_ids": [Command.set([user.id for user in users])], **values})

        both, own, theirs, nobody = task([boss, worker], 3), task([boss], 9), task([worker], 5), task([], 4)
        task([boss], -2)
        task([boss], 20, state="1_done")
        task([boss], 20, state="1_canceled")
        just_now = task([boss], 0, date_deadline=self.now - timedelta(minutes=5))

        tile, found = self.assertTile("overdue_tasks", boss, "mine", own + both + just_now)
        self.assertEqual(set(found.ids), set((own + both + just_now).ids))
        self.assertEqual((tile["count"], tile["oldest_days"], tile["scope"]), (3, 9, "mine"))
        self.assertGreaterEqual(tile["unassigned"]["count"], 1)
        self.assertIn(nobody, Task.search(tile["unassigned"]["action"]["domain"]))
        _tile, found = self.assertTile("overdue_tasks", boss, "team", theirs + both)
        self.assertEqual(set(found.ids), set((theirs + both).ids))
        self.assertTile("overdue_tasks", boss, "all", own + both + theirs + nobody + just_now)
        self.assertTyped("overdue tasks", boss, own)

    def test_tickets(self):
        Ticket = self.need("helpdesk.ticket")
        boss, worker = self.boss_and_worker("helpdesk.group_helpdesk_user")
        team = self.env["helpdesk.team"].create({"name": "Overdue", "use_sla": True})
        first = team.stage_ids.filtered(lambda stage: not stage.fold)[:1]
        last = team.stage_ids.filtered("fold")[:1] or self.env["helpdesk.stage"].create(
            {"name": "Closed", "fold": True, "team_ids": [Command.link(team.id)]})
        self.env["helpdesk.sla"].create({"name": "Answer", "team_id": team.id, "stage_id": last.id, "time": 1})

        def ticket(user, days):
            record = Ticket.create({
                "name": "Overdue ticket", "team_id": team.id, "stage_id": first.id, "user_id": user and user.id})
            record.sla_status_ids.deadline = self.now - timedelta(days=days)
            self.env.flush_all()
            self.assertTrue(record.sla_deadline)
            return record

        own, theirs, later, closed = ticket(boss, 6), ticket(worker, 2), ticket(boss, -3), ticket(boss, 8)
        closed.stage_id = last
        tile, found = self.assertTile("overdue_tickets", boss, "mine", own)
        self.assertEqual((found, tile["oldest_days"]), (own.with_user(boss), 6))
        _tile, found = self.assertTile("overdue_tickets", boss, "team", theirs)
        self.assertEqual(found, theirs.with_user(boss))
        _tile, found = self.assertTile("overdue_tickets", boss, "all", own + theirs)
        self.assertFalse((later + closed) & found.with_env(self.env))
        self.assertTyped("overdue tickets", boss, own)

    def test_maintenance(self):
        Request = self.need("maintenance.request")
        boss, worker = self.boss_and_worker("maintenance.group_equipment_manager")

        def request(user, days, **values):
            return Request.create({
                "name": "Overdue maintenance", "user_ids": [Command.set(user.ids)],
                "schedule_date": self.now - timedelta(days=days), **values})

        own, theirs = request(boss, 7), request(worker, 4)
        request(boss, -2)
        request(boss, 9, state="done")
        request(boss, 9, state="cancelled")
        tile, found = self.assertTile("overdue_maintenance", boss, "mine", own)
        self.assertEqual((found, tile["oldest_days"]), (own.with_user(boss), 7))
        _tile, found = self.assertTile("overdue_maintenance", boss, "team", theirs)
        self.assertEqual(found, theirs.with_user(boss))
        self.assertTyped("overdue maintenance", boss, own)

    def activity(self, record, user, days):
        return record.activity_schedule(
            "mail.mail_activity_data_todo", self.today - timedelta(days=days), summary="Overdue call", user_id=user.id)

    def test_activities(self):
        boss, worker = self.boss_and_worker("base.group_partner_manager")
        partner = self.env["res.partner"].create({"name": "Overdue partner"})
        own, theirs = self.activity(partner, boss, 8), self.activity(partner, worker, 3)
        self.activity(partner, boss, 0)
        done = self.activity(partner, boss, 12)
        done.action_done()
        tile, found = self.assertTile("overdue_activities", boss, "mine", own)
        self.assertEqual((found, tile["oldest_days"]), (own.with_user(boss), 8))
        _tile, found = self.assertTile("overdue_activities", boss, "team", theirs)
        self.assertEqual(found, theirs.with_user(boss))
        view = self.env["mail.activity"].get_view(tile["action"]["views"][0][0], "list")
        self.assertIn('action="action_open_document"', view["arch"])
        response = self.env["global.search.manager"].with_user(boss).execute_search("Overdue call", limit=100)
        self.assertNotIn("mail.activity", {row["model"] for row in response["results"]})

    def test_hidden_activities_do_not_hide_others(self):
        """Odoo applies the limit before the access check."""
        user = self.user("limited")
        secret = self.env["ir.model"]._get("res.partner")
        self.env["ir.access"].create({"operation": "crud", 
            "name": "Hidden partner", "model_id": secret.id, "domain": "[('name', '!=', 'Overdue secret')]"})
        hidden = self.env["res.partner"].create({"name": "Overdue secret"})
        other = self.user("other", "base.group_partner_manager")
        for days in (900, 901, 902):
            self.activity(hidden, other, days)
        own = self.activity(self.env["res.partner"].create({"name": "Overdue open"}), user, 890)
        self.env.flush_all()
        scopes = self.env["global.search.work.scope"].with_user(user)
        domain = [("summary", "=", "Overdue call"), ("date_deadline", "<", str(self.today))]
        self.assertEqual(scopes._count("mail.activity", domain, 2), 1)
        self.assertEqual(scopes._oldest("mail.activity", domain)[0], own.date_deadline)

    # -- Settings of a rule ------------------------------------------------------

    def field(self, model_name, name):
        return self.env["ir.model.fields"]._get(model_name, name)

    def rule(self, key):
        return self.Rule.search([("key", "=", key)])

    def test_days_overdue(self):
        partner = self.env["res.partner"].create({"name": "Overdue partner"})
        user = self.user("days", "base.group_partner_manager")
        by_day = {days: self.activity(partner, user, days) for days in (0, 1, 2, 3, 4)}
        rule = self.rule("overdue_activities")
        for days, expected in ((0, (1, 2, 3, 4)), (1, (1, 2, 3, 4)), (3, (3, 4)), (4, (4,))):
            rule.days_overdue = days
            tile = self.tile("overdue_activities", user, "mine")
            found = self.env["mail.activity"].search(tile["action"]["domain"])
            self.assertEqual(set(found.ids), {by_day[day].id for day in expected}, days)
        rule.days_overdue = 5
        self.assertFalse((self.tile("overdue_activities", user, "mine") or {"count": 0})["count"])
        for days in (-1, 5000):
            with self.assertRaises(ValidationError):
                rule.days_overdue = days

    def test_days_overdue_with_a_time(self):
        Task = self.need("project.task")
        user = self.user("times", "project.group_project_user")
        user.tz = "Asia/Karachi"
        project = self.env["project.project"].create({"name": "Overdue", "privacy_visibility": "employees"})
        midnight = fields.Datetime.to_datetime(
            self.env["global.search.attention.check"].with_user(user).with_context(tz=user.tz)._day_start())
        before, after = (Task.create({
            "name": "Overdue", "project_id": project.id, "user_ids": [Command.set(user.ids)],
            "date_deadline": midnight + timedelta(minutes=minutes)}) for minutes in (-1, 0))
        rule = self.rule("overdue_tasks")
        rule.days_overdue = 1
        domain = rule.with_user(user).with_context(tz=user.tz)._build_domain()
        self.assertEqual(Task.search([("id", "in", (before + after).ids)] + domain), before)
        rule.days_overdue = 2
        domain = rule.with_user(user).with_context(tz=user.tz)._build_domain()
        self.assertFalse(Task.search([("id", "in", (before + after).ids)] + domain))

    def test_question_follows_the_tile(self):
        self.need("project.task")
        tile, question = self.rule("overdue_tasks"), self.rule("overdue_tasks_intent")
        self.assertEqual((question.date_field_id, question.days_overdue), (tile.date_field_id, 0))
        tile.write({"date_field_id": self.field("project.task", "create_date").id, "days_overdue": 7})
        self.assertEqual((question.date_field_id.name, question.days_overdue), ("create_date", 7))
        question.days_overdue = 2
        self.assertEqual(tile.days_overdue, 7)

    def test_other_owner_and_date(self):
        """The tile, its age, order and list go by the chosen fields."""
        Order = self.need("sale.order")
        boss, worker = self.boss_and_worker("sales_team.group_sale_salesman_all_leads")
        partner = self.env["res.partner"].create({"name": "Overdue partner"})

        def order(user, days):
            record = Order.create({"partner_id": partner.id, "user_id": worker.id, "commitment_date": self.now - timedelta(days=days)})
            self.env.cr.execute("UPDATE sale_order SET create_uid = %s WHERE id = %s", [user.id, record.id])
            return record

        own, older, theirs, later = order(boss, 3), order(boss, 6), order(worker, 4), order(boss, -1)
        self.env.invalidate_all()
        provider = self.env["global.search.provider.config"].search([("model_name", "=", "sale.order")])
        self.Rule.create({
            "name": "Late to deliver", "key": "overdue_test", "provider_id": provider.id, "section": "operations",
            "owner_field_id": self.field("sale.order", "create_uid").id,
            "date_field_id": self.field("sale.order", "commitment_date").id,
        })
        tile, found = self.assertTile("overdue_test", boss, "mine", own + older)
        self.assertFalse((theirs + later) & found.with_env(self.env))
        self.assertGreaterEqual(tile["oldest_days"], 6)
        view = etree.fromstring(self.env["sale.order"].get_view(tile["action"]["views"][0][0], "list")["arch"])
        self.assertEqual(view.get("default_order"), "commitment_date, id")
        _tile, found = self.assertTile("overdue_test", boss, "team", theirs)
        self.assertFalse((own + older + later) & found.with_env(self.env))

    def test_manufacturing_by_one_date(self):
        Production = self.need("mrp.production")
        product = self.env["product.product"].create({"name": "Overdue part", "type": "consu"})
        order = Production.create({"product_id": product.id, "date_start": self.now - timedelta(days=10)})
        order.write({"date_finished": self.now - timedelta(days=9), "date_deadline": self.now + timedelta(days=9)})
        rule = self.rule("overdue_manufacturing")
        # Replanned, but still in time for its deadline.
        self.assertNotIn(order, Production.search(rule._resolve()[1]))
        order.date_deadline = False
        self.assertIn(order, Production.search(rule._resolve()[1]))
        order.date_deadline = self.now + timedelta(days=9)
        rule.date_field_id = self.field("mrp.production", "date_deadline")
        self.assertNotIn(order, Production.search(rule._resolve()[1]))
        rule.write({"date_field_id": self.field("mrp.production", "date_finished").id, "days_overdue": 9})
        self.assertIn(order, Production.search(rule._resolve()[1]))
        rule.days_overdue = 10
        self.assertNotIn(order, Production.search(rule._resolve()[1]))

    def test_wrong_fields_are_refused(self):
        rule = self.rule("overdue_activities")
        for name, field in (
            ("owner_field_id", self.field("res.partner", "user_id")),
            ("owner_field_id", self.field("mail.activity", "activity_type_id")),
            ("date_field_id", self.field("res.partner", "create_date")),
            ("date_field_id", self.field("mail.activity", "summary")),
        ):
            with self.assertRaises(ValidationError), self.cr.savepoint():
                rule[name] = field

    def test_field_the_user_may_not_read(self):
        partner = self.env["res.partner"].create({"name": "Overdue partner"})
        user = self.user("reader", "base.group_partner_manager")
        self.activity(partner, user, 3)
        self.assertTrue(self.tile("overdue_activities", user, "mine"))
        self.patch(self.env["mail.activity"]._fields["user_id"], "groups", "base.group_system")
        self.assertIsNone(self.tile("overdue_activities", user, "mine"))

    def test_icon_of_a_tile(self):
        partner = self.env["res.partner"].create({"name": "Overdue partner"})
        user = self.user("icons", "base.group_partner_manager")
        self.activity(partner, user, 3)
        rule = self.rule("overdue_activities")
        self.assertFalse(rule.icon)

        def shown():
            tile = self.tile("overdue_activities", user, "mine")
            return tile["module_icon"], tile["icon"]

        self.assertEqual(shown()[0], "/mail/static/description/icon.png")
        rule.icon = "fa-truck"
        self.assertEqual(shown(), ("", "fa-truck"))
        logos = self.env["global.search.provider.config"].available_app_icons()
        self.assertTrue(logos)
        rule.icon = logos[0]["path"]
        self.assertEqual(shown()[0], logos[0]["path"])
        for wrong in ("truck", "https://example.com/a.png", "//example.com/a.png", "fa-truck x"):
            with self.assertRaises(ValidationError), self.cr.savepoint():
                rule.icon = wrong
        with self.assertRaises(AccessError):
            self.env["global.search.provider.config"].with_user(user).available_app_icons()

    def test_symbols_exist(self):
        with file_open("prisma_global_search/static/src/js/icon_field.js") as script:
            symbols = re.findall(r'\["(fa-[a-z0-9-]+)", _t\("([^"]+)"\)\]', script.read())
        # Odoo 20 draws them with its Material Symbols: each has a symbol of that font.
        with file_open("prisma_global_search/static/src/js/icons.js") as script:
            mapping = dict(re.findall(r'"(fa-[a-z0-9-]+)": "([a-z0-9_]*)"', script.read()))
        with file_open("web/tooling/icons/icons_wishlist.txt") as wishlist:
            font = set(wishlist.read().split())
        self.assertFalse({mapping[name] for name, _label in symbols if name in mapping} - font)
        known = {name for name, symbol in mapping.items() if symbol}
        self.assertGreater(len(symbols), 80)
        self.assertFalse({name for name, _label in symbols} - known)
        for column in zip(*symbols):
            self.assertEqual(len(column), len(set(column)), "each symbol and name once")

    def test_now_needs_a_time(self):
        provider = self.env["global.search.provider.config"].search([("model_name", "=", "mail.activity")])
        field = self.env["ir.model.fields"]._get("mail.activity", "date_deadline")
        with self.assertRaises(ValidationError):
            self.Rule.create({
                "name": "Wrong", "key": "overdue_wrong", "provider_id": provider.id,
                "condition_ids": [Command.create({"field_id": field.id, "operator": "<", "value_source": "now"})]})
