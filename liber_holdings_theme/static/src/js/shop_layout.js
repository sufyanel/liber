/** @odoo-module **/
/**
 * Grid / list switch of the shop, as on Odoo 17 ("Grid or List button", dropped by Odoo 20).
 * The page already holds both layouts; the switch toggles the 17 class on #products_grid and keeps the
 * visitor's choice in the session (same key as 17), so pagination, filters and categories keep it.
 */
import { Interaction } from "@web/public/interaction";
import { registry } from "@web/core/registry";
import { rpc } from "@web/core/network/rpc";

export class LiberShopLayout extends Interaction {
    static selector = ".o_wsale_apply_layout";
    dynamicContent = {
        "input[name='wsale_products_layout']": { "t-on-change": this.onChange },
    };

    onChange(ev) {
        const input = ev.currentTarget;
        const isList = input.value === "list";
        for (const label of this.el.querySelectorAll("label")) {
            label.classList.toggle("active", label.htmlFor === input.id);
        }
        document.getElementById("products_grid")?.classList.toggle("o_wsale_layout_list", isList);
        rpc("/shop/save_shop_layout_mode", { layout_mode: isList ? "list" : "grid" });
    }
}

registry.category("public.interactions").add("liber_holdings_theme.shop_layout", LiberShopLayout);
