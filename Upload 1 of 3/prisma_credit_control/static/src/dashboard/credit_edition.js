/**
 * Edition settings. The Online edition ships the same dashboard with its own copy
 * of this file, where models and fields carry the x_ prefix.
 */
export const creditEdition = {
    name: "full",
    model(name) {
        return `prisma.credit.${name}`;
    },
    field(name) {
        return name;
    },
    /** Recalculate every credit file of the current company. */
    async refresh(orm) {
        return orm.call("prisma.credit.dashboard", "js_refresh", []);
    },
    accountAction: "prisma_credit_control.action_credit_account",
    requestAction: "prisma_credit_control.action_credit_request",
    eventAction: "prisma_credit_control.action_credit_event",
    extensionAction: "prisma_credit_control.action_credit_extension",
    policyAction: "prisma_credit_control.action_credit_policy",
    settingsAction: "prisma_credit_control.action_credit_settings",
};
