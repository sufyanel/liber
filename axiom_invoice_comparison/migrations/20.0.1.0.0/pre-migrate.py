"""17.0 installed this module through Apps > Import Module (data only: never updated by -u, Python not
loaded). From Odoo 20 it ships as code in the repository, so it becomes a regular module."""


def migrate(cr, version):
    cr.execute("UPDATE ir_module_module SET imported = false WHERE name = %s AND imported", ['axiom_invoice_comparison'])
