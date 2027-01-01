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
    lineModel: "x_prisma_forecast_line",
    snapshotModel: "x_prisma_forecast_snapshot",
    linePrefix: "x_",
    linesAction: "prisma_stock_forecast_online.action_forecast_lines",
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
    async refreshPlanning(orm, companyIds) {
        if (!libraryId) {
            const loaded = await rpc("/web/action/load", { action_id: LIBRARY });
            libraryId = loaded.id;
        }
        return rpc("/web/action/run", {
            action_id: libraryId,
            context: {
                ...user.context,
                forecast_op: "planning",
                forecast_company_ids: companyIds,
                active_model: false,
                active_ids: [],
            },
        });
    },
};

export function pf(name) {
    return edition.prefix + name;
}

/** Field name on the planning line and snapshot models. */
export function lf(name) {
    return edition.linePrefix + name;
}
