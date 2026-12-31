import { rpc } from "@web/core/network/rpc";
import { user } from "@web/core/user";

const LIBRARY = "prisma_stock_forecast_online.action_forecast_library";
let libraryId = null;

/**
 * Edition settings for Odoo Online: fields carry the x_ prefix and the
 * figures are recalculated by a server action.
 */
export const edition = {
    name: "online",
    prefix: "x_prisma_",
    refreshOnOpenClient: true,
    async refreshOrderpoints(orm, ids) {
        if (!libraryId) {
            const loaded = await rpc("/web/action/load", { action_id: LIBRARY });
            libraryId = loaded.id;
        }
        return rpc("/web/action/run", {
            action_id: libraryId,
            context: {
                ...user.context,
                forecast_op: "refresh",
                forecast_ids: ids || false,
                active_model: false,
                active_ids: [],
            },
        });
    },
};

export function pf(name) {
    return edition.prefix + name;
}
