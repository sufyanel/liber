from odoo.exceptions import AccessError, ValidationError
from odoo.tests import TransactionCase, new_test_user, tagged

from odoo.addons.prisma_global_search.models.compat import has_access


@tagged("post_install", "-at_install")
class TestLogNotes(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        if "sale.order" not in cls.env or "mail.message" not in cls.env:
            cls.skipTest(cls, "Sales is needed")
        cls.manager = cls.env["global.search.manager"]
        cls.partner = cls.env["res.partner"].create({"name": "Quillon Notes"})
        cls.order = cls.env["sale.order"].create({"partner_id": cls.partner.id})

    def found(self, query, manager=None):
        response = (self.manager if manager is None else manager).execute_search(query, limit=25)
        return {(row["model"], row["id"]): row for row in response["results"]}

    def test_log_note_and_message(self):
        self.order._message_log(body="Forklift zorbalite was broken on arrival", message_type="comment")
        self.partner.message_post(
            body="Please call before zorbalite delivery", message_type="comment", subtype_xmlid="mail.mt_comment")
        rows = self.found("zorbalite")
        reason = rows["sale.order", self.order.id]["match_reason"]
        self.assertEqual(reason["field_label"], "Log note")
        self.assertEqual(reason["value"][reason["start"]:reason["end"]], "zorbalite")
        self.assertEqual(rows["res.partner", self.partner.id]["match_reason"]["field_label"], "Message")
        self.assertIn(("sale.order", self.order.id), self.found("broken ZORBALITE"))
        self.assertIn(("sale.order", self.order.id), self.found("so zorbalite"))
        self.assertNotIn(("res.partner", self.partner.id), self.found("so zorbalite"))
        self.assertNotIn(("sale.order", self.order.id), self.found("zorbalite nowhere"))

    def test_automatic_messages_and_markup_are_left_out(self):
        self.order.message_post(body="zorbalite tracked", message_type="notification")
        self.order.message_post(body="plain", message_type="comment")
        self.env["mail.message"].search([
            ("model", "=", "sale.order"), ("res_id", "=", self.order.id), ("message_type", "=", "comment"),
        ]).body = '<p><a href="https://example.com/zorbalink">plain</a></p>'
        self.assertNotIn(("sale.order", self.order.id), self.found("zorbalite"))
        self.assertNotIn(("sale.order", self.order.id), self.found("zorbalink"))

    def test_a_field_ranks_above_a_note(self):
        self.order._message_log(body="ask Zorbanov first", message_type="comment")
        partner = self.env["res.partner"].create({"name": "Zorbanov"})
        response = self.manager.execute_search("zorbanov", limit=25)
        keys = [(row["model"], row["id"]) for row in response["results"]]
        self.assertLess(keys.index(("res.partner", partner.id)), keys.index(("sale.order", self.order.id)))

    def test_notes_of_hidden_documents_stay_hidden(self):
        self.order.user_id = self.env.ref("base.user_admin")
        self.order._message_log(body="zorbalite secret", message_type="comment")
        nobody = new_test_user(self.env, "notes.nobody", "base.group_user")
        own_only = new_test_user(self.env, "notes.own", "sales_team.group_sale_salesman")
        manager = new_test_user(self.env, "notes.all", "sales_team.group_sale_salesman_all_leads")
        for user, visible in ((nobody, False), (own_only, False), (manager, True)):
            with self.subTest(user=user.login):
                rows = self.found("zorbalite", self.manager.with_user(user))
                self.assertEqual(("sale.order", self.order.id) in rows, visible)


@tagged("post_install", "-at_install")
class TestCreateKey(TransactionCase):
    def setUp(self):
        super().setUp()
        groups = "base.group_user,base.group_partner_manager"
        self.users = [new_test_user(self.env, "create.%s" % name, groups) for name in ("a", "b", "c")]

    def creates(self, user, query):
        response = self.env["global.search.manager"].with_user(user).execute_search(query)
        return bool(response["parsed_shorthand"].get("is_create_shortcut"))

    def test_every_user_has_their_own(self):
        plus, star, word = self.users
        star.with_user(star).global_search_create_key = "*"
        word.with_user(word).global_search_create_key = "new"
        for user, works, other in (
            (plus, ("contact+", "contact +"), ("contact*", "contact new")),
            (star, ("contact*", "contact *"), ("contact+", "contact new")),
            (word, ("contact new", "Contact NEW"), ("contact+", "contactnew")),
        ):
            for query in works:
                self.assertTrue(self.creates(user, query), (user.login, query))
            for query in other:
                self.assertFalse(self.creates(user, query), (user.login, query))

    def test_nobody_changes_the_key_of_others(self):
        mine, other = self.users[:2]
        with self.assertRaises(AccessError):
            other.with_user(mine).global_search_create_key = "*"
        self.assertFalse(self.env["res.users"]._fields["global_search_create_key"].store)

    def test_only_keys_without_another_meaning(self):
        for key in ("1", "/", '"', "new one", "a+", "++++"):
            with self.subTest(key), self.assertRaises(ValidationError):
                self.users[0].global_search_create_key = key

    def test_in_preferences(self):
        arch = self.env["res.users"].with_user(self.users[0]).get_view(
            self.env.ref("base.view_users_form_simple_modif").id, "form")["arch"]
        self.assertIn("global_search_create_key", arch)

    def test_setting_applies_to_those_without_their_own(self):
        plain, own = self.users[:2]
        own.with_user(own).global_search_create_key = "*"
        self.env["res.config.settings"].create({"global_search_create_key": "new"}).execute()
        self.assertEqual(self.env["res.config.settings"].create({}).global_search_create_key, "new")
        self.assertTrue(self.creates(plain, "contact new"))
        self.assertFalse(self.creates(plain, "contact+"))
        self.assertTrue(self.creates(own, "contact*"))
        own.with_user(own).write({"global_search_create_mode": "default"})
        self.assertTrue(self.creates(own, "contact new"))
        with self.assertRaises(ValidationError):
            self.env["res.config.settings"].create({"global_search_create_key": "1"}).execute()

    def test_keys_to_press(self):
        plain, own = self.users[:2]

        def pressed(user, query):
            return self.env["global.search.manager"].with_user(user).execute_search(query).get("quick_create")
        self.assertFalse(pressed(plain, "contact"), "a sign is typed, not pressed")
        self.env["res.config.settings"].create({"global_search_create_mode": "shift+enter"}).execute()
        settings = self.env["res.config.settings"].create({})
        self.assertEqual(settings.global_search_create_mode, "shift+enter")
        self.assertEqual(plain._global_search_create(), ("shift+enter", "+"))
        self.assertEqual(pressed(plain, "contact")["action"]["res_model"], "res.partner")
        self.assertFalse(pressed(plain, "contact azure"))
        self.assertFalse(pressed(plain, "azure"))
        self.assertTrue(self.creates(plain, "contact+"), "typing + keeps working")
        own.with_user(own).write({"global_search_create_mode": "shift"})
        self.env.invalidate_all()
        self.assertEqual(own._global_search_create(), ("shift", "+"))
        self.assertEqual(own.global_search_create_mode, "shift")
        own.with_user(own).write({"global_search_create_mode": "text", "global_search_create_key": "*"})
        self.assertEqual(own._global_search_create(), (None, "*"))
        self.assertFalse(pressed(own, "contact"))

    def test_only_what_may_be_created(self):
        reader = new_test_user(self.env, "create.reader", "base.group_user")
        reader.global_search_create_mode = "enter"
        self.assertFalse(has_access(
            self.env["purchase.order" if "purchase.order" in self.env else "res.users"].with_user(reader), "create"))
        for query in ("so", "po", "inv"):
            with self.subTest(query):
                response = self.env["global.search.manager"].with_user(reader).execute_search(query)
                self.assertFalse(response.get("quick_create"))
                self.assertFalse(self.creates(reader, query + "+"))
