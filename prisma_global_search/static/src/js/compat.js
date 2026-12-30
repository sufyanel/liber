// The few Odoo services the search uses, in one place.
import { router } from "@web/core/browser/router";
import { rpc as odooRpc, rpcBus } from "@web/core/network/rpc";
import { user as odooUser } from "@web/core/user";

export const user = {
    get context() {
        return odooUser.context;
    },
    get userId() {
        return odooUser.userId;
    },
    get activeCompanies() {
        return odooUser.activeCompanies || [];
    },
    get isAdmin() {
        return Boolean(odooUser.isAdmin);
    },
};

export function rpc(url, params = {}, settings = {}) {
    return odooRpc(url, params, settings);
}

/** Called with the event of every answered request. */
export function onRpcResponse(listener) {
    rpcBus.addEventListener("RPC:RESPONSE", listener);
}

export function recordUrl({ model, resId }) {
    return router.stateToUrl({ model, resId });
}

/** Odoo 20 opens an action in a new tab by itself. */
export function openActionInNewTab(env, action) {
    return env.services.action.doAction(action, { newWindow: true });
}
