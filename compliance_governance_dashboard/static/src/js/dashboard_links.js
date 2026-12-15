/** @odoo-module **/
// Compliance dashboard: links inside the dashboard and the "Getting started" list open in the SAME tab.
// Odoo's read-only HTML viewer may force target="_blank" on links; this removes it for these links only, so
// Odoo's router opens them in-app (no page reload, menu bar kept). The href is unchanged, so right-click >
// "Open link in new tab" (and Ctrl/Cmd/middle click) still open a new tab.
import { patch } from "@web/core/utils/patch";

window.cgComplianceVersion = "5.8.0";
import { HtmlViewer } from "@html_editor/components/html_viewer/html_viewer";

patch(HtmlViewer.prototype, {
    retargetLink(link) {
        if (link.closest(".cg, .cg-setup")) {
            link.removeAttribute("target");
            link.removeAttribute("rel");
            if (!link.dataset.cgSameTab) {
                link.dataset.cgSameTab = "1";
                link.addEventListener("click", (ev) => {
                    if (ev.ctrlKey || ev.metaKey || ev.shiftKey) {
                        ev.stopPropagation(); // let the browser open a new tab/window
                    }
                });
            }
            return;
        }
        return super.retargetLink(...arguments);
    },
});
