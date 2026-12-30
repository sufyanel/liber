from odoo import models


class IrModuleModule(models.Model):
    _inherit = "ir.module.module"

    def write(self, values):
        result = super().write(values)
        if (
            values.get("state") in {"installed", "uninstalled", "to upgrade"}
            and any(module.name != "prisma_global_search" for module in self)
        ):
            # The job runs after the module registry transition, never inside the
            # installation transaction that is currently mutating models.
            self.env["global.search.preset.service"]._schedule_sync()
        return result
