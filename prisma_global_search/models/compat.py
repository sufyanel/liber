"""Small helpers shared by the search code, on top of Odoo 20."""
from odoo.fields import Domain  # noqa: F401  (re-exported for the other files)
from odoo.tools.translate import code_translations

MODULE = "prisma_global_search"


def has_access(records, operation):
    """Whether the user may do this with every one of the records."""
    return records.has_access(operation)


def check_access(records, operation):
    records.check_access(operation)


def filtered_access(records, operation):
    """The records the user may do this with."""
    return records._filtered_access(operation)


def has_field_access(records, field):
    return records.env.su or not field.groups or records.env.user.has_groups(field.groups)


def language(env, code):
    """The installed language of a code, or an empty record."""
    return env["res.lang"]._lang_get(code)


def translator(env):
    """Odoo's ``env._`` for functions without a self."""
    def translate(source, *args, **kwargs):
        text = code_translations.get_python_translations(MODULE, env.lang or "en_US").get(source, source)
        return text % (args or kwargs) if args or kwargs else text
    return translate
