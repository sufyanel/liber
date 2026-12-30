import { browser } from "@web/core/browser/browser";
import { registry } from "@web/core/registry";

/** Odoo's own link action puts its address in front of anything that isn't a web page. */
registry.category("actions").add("global_search_write_email", (env, action) => {
    browser.location.href = action.params.url;
    return { type: "ir.actions.act_window_close" };
});
