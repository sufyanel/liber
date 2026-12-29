{
    "name": "Liber: company header on delivery slips and expense reports",
    "summary": "Prints the document's own company in the header of delivery slips and expense reports when several companies are selected",
    "description": """
In Odoo 20 the delivery slip and the expense report call the external layout without passing the
document's company, so with several companies selected the header, address and EIN of the current
company are printed (for example Liber Holdings on a Tooling Components delivery). Invoices, quotations,
purchase orders and payment receipts already pass their company; this module does the same for these two.
""",
    "version": "20.0.1.0.0",
    "category": "Hidden",
    "author": "Axiom World",
    "license": "LGPL-3",
    "depends": ["stock", "hr_expense"],
    "data": ["views/report_templates.xml"],
    "installable": True,
}
