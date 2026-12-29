/* Liber: Website app "Redirecting..." dialog raised
 *   TypeError: Cannot read properties of null (reading 'replaceWith')  at WebsitePreview._onPageUnload
 * When a website has its own domain (e.g. liberholding.com) and the backend is opened on another host
 * (liber.odoo.com), Odoo shows the redirect dialog before the preview frames have loaded. Leaving the page then
 * copies the page into the hidden fallback frame, which has no document element yet.
 * Odoo 20: the preview is WebsiteBuilderClientAction and the method is onPageUnload (it already checks the two
 * documents, not their root element). The redirect itself is normal Odoo behaviour; this only skips the copy
 * when there is nothing to copy into. */
import { patch } from "@web/core/utils/patch";
import { WebsiteBuilderClientAction } from "@website/client_actions/website_preview/website_builder_action";

patch(WebsiteBuilderClientAction.prototype, {
    onPageUnload() {
        const websiteDoc = this.websiteContent()?.contentDocument;
        const fallBackDoc = this.iframefallback()?.contentDocument;
        if (!websiteDoc?.documentElement || !fallBackDoc?.documentElement) {
            return;
        }
        return super.onPageUnload(...arguments);
    },
});
