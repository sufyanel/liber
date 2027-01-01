import { rpc } from "@web/core/network/rpc";
import { user } from "@web/core/user";

let refreshId = null;

/**
 * Edition settings for Odoo Online: models and fields carry the x_ prefix and the
 * figures are recalculated by a server action.
 */
export const creditEdition = {
    name: "online",
    model(name) {
        return `x_prisma_credit_${name}`;
    },
    field(name) {
        return `x_${name}`;
    },
    async refresh() {
        if (!refreshId) {
            const loaded = await rpc("/web/action/load", { action_id: "prisma_credit_control_online.action_dashboard_refresh" });
            refreshId = loaded.id;
        }
        return rpc("/web/action/run", {
            action_id: refreshId,
            context: { ...user.context, active_model: false, active_ids: [] },
        });
    },
    accountAction: "prisma_credit_control_online.action_credit_account",
    requestAction: "prisma_credit_control_online.action_credit_request",
    eventAction: "prisma_credit_control_online.action_credit_event",
    extensionAction: "prisma_credit_control_online.action_credit_extension",
    policyAction: "prisma_credit_control_online.action_credit_policy",
    settingsAction: "prisma_credit_control_online.action_credit_settings",
};
