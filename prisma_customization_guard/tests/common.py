from odoo.tests import TransactionCase, new_test_user

P = "prisma_customization_guard."


class GuardCase(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.params = cls.env["ir.config_parameter"].sudo()
        cls.params.set_str(P + "lock_enabled", "False")
        cls.editor = new_test_user(
            cls.env, login="pcg_editor", name="Erin Editor",
            groups="base.group_system,prisma_customization_guard.group_editor")
        cls.admin_not_editor = new_test_user(
            cls.env, login="pcg_admin", name="Adam Admin", groups="base.group_system")
        cls.auditor = new_test_user(
            cls.env, login="pcg_auditor", name="Ada Auditor",
            groups="base.group_user,prisma_customization_guard.group_auditor")
        cls.employee = new_test_user(cls.env, login="pcg_employee", name="Emma Employee", groups="base.group_user")
        cls.partner_model = cls.env["ir.model"]._get("res.partner")

    def set_param(self, name, value):
        self.params.set_str(P + name, str(value))

    def changes(self, res_model=None, **extra):
        domain = [(k, "=", v) for k, v in extra.items()]
        if res_model:
            domain.append(("res_model", "=", res_model))
        return self.env["pcg.change"].sudo().search(domain)

    def make_field(self, user, name="x_pcg_note", label="Delivery Note"):
        return self.env["ir.model.fields"].with_user(user).create({
            "name": name,
            "field_description": label,
            "model_id": self.partner_model.id,
            "ttype": "char",
        })

    def make_view(self, user, arch=None, **vals):
        values = {
            "name": "pcg.test.partner.form",
            "model": "res.partner",
            "inherit_id": self.env.ref("base.view_partner_form").id,
            "arch": arch or "<xpath expr=\"//field[@name='name']\" position=\"after\"><field name=\"ref\"/></xpath>",
        }
        values.update(vals)
        return self.env["ir.ui.view"].with_user(user).create(values)
