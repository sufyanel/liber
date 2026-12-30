import logging

from odoo import models

from . import search_text

_logger = logging.getLogger(__name__)


class IrHttp(models.AbstractModel):
    _inherit = "ir.http"

    def session_info(self):
        """The browser reacts to the key that creates a record."""
        info = super().session_info()
        if info.get("is_internal_user"):
            press, text = None, search_text.CREATE_KEY
            try:
                # Nothing here may keep people out of Odoo.
                with self.env.cr.savepoint():
                    press, text = self.env.user._global_search_create()
            except Exception as exc:  # noqa: BLE001 see above
                _logger.warning("Global Search create key unavailable (%s)", type(exc).__name__)
            info["global_search_create"] = {"press": press or "", "text": text}
        return info
