"""Liber Holdings: from 17.0 this module was installed with Apps > Import Module. In Odoo 20 it ships from the
repository, so it must become a regular module, otherwise Odoo skips it on every update."""


def migrate(cr, version):
    cr.execute("UPDATE ir_module_module SET imported = false WHERE name = %s AND imported",
               ['compliance_governance_dashboard'])
