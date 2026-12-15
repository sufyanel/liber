import { EmbedCode } from "@website/snippets/s_embed_code/embed_code";
import { patch } from "@web/core/utils/patch";

/**
 * Liber fix for the Embed Code snippet (contact forms on the RBC / Tooling Components sites).
 *
 * Older or manually edited snippets can keep the saved <template> but lose the live
 * ".s_embed_code_embedded" container, or the reverse. Odoo expects both: destroy() (run when
 * entering the editor or translation mode) calls replaceChildren() on the container and reads
 * the template, and crashes when one is missing. Odoo 20 port of the 17.0 public widget patch.
 */
patch(EmbedCode.prototype, {
    setup() {
        const el = this.el;
        let template = el.querySelector("template.s_embed_code_saved");
        if (!el.querySelector(".s_embed_code_embedded")) {
            const container = el.ownerDocument.createElement("div");
            container.className = "s_embed_code_embedded container o_not_editable";
            const nodes = [...el.childNodes].filter((node) => node !== template);
            const hasContent = nodes.some(
                (node) =>
                    node.nodeType === Node.ELEMENT_NODE ||
                    (node.nodeType === Node.TEXT_NODE && node.textContent.trim())
            );
            if (hasContent) {
                // Keep existing content (and any translated text) when only its wrapper is missing.
                container.append(...nodes);
            } else if (template) {
                const content = template.content.cloneNode(true);
                if (this.env.isEditMode?.() || document.body.classList.contains("editor_enable")) {
                    content.querySelectorAll("script").forEach((script) => script.remove());
                }
                container.append(content);
            }
            el.append(container);
        }
        if (!template) {
            // Legacy content without a saved copy: save the current content as the template.
            template = el.ownerDocument.createElement("template");
            template.className = "s_embed_code_saved";
            template.content.append(...[...el.querySelector(".s_embed_code_embedded").childNodes].map((n) => n.cloneNode(true)));
            el.prepend(template);
        }
        super.setup();
    },
});
