import { onWillDestroy, useListener } from "@odoo/owl";
import { browser } from "@web/core/browser/browser";
import { router } from "@web/core/browser/router";
import { useEnv } from "@web/owl2/utils";
import { hasTouch } from "@web/core/browser/feature_detection";
import { _t } from "@web/core/l10n/translation";
import { registry } from "@web/core/registry";
import { onRpcResponse, rpc, user } from "./compat";
import { patch } from "@web/core/utils/patch";
import { session } from "@web/session";
import { computeAppsAndMenuItems } from "@web/webclient/menus/menu_helpers";
import "@web/core/commands/default_providers";
import { CommandPalette } from "@web/core/commands/command_palette";
import {
    BusinessRecordItem,
    CustomerGatewayItem,
    CustomerDisambiguationItem,
    DocumentFocusedItem,
    ViewAllItem,
    QuickCreateItem,
    NeedsAttentionItem,
    WorkScopeItem,
    FinancialStatementItem,
    IntentBannerItem,
    SearchNoticeItem,
    AppMenuItem,
    PreviousSearchItem,
    FacetedFilterItem,
    SearchPaletteFooter,
    GlobalSearchSystrayItem,
    activateModuleMenu,
    createKey,
    getActiveCompanyIds,
    getRecordUrl,
    openAction,
    setActivePalette,
    setPaletteFooterMode,
    setRecordOpenedHandler,
} from "./search_command_items";

// == Search button in the top bar

registry.category("systray").add("global_search_systray", {
    Component: GlobalSearchSystrayItem,
}, { sequence: 10 });

// == The palette and the home screen of Odoo

let activePalette = null;
/** Typing on Odoo's home screen is how people open an app. */
let isFromHomeScreen = false;
/** Letters typed on the home screen while the window opens belong to the search
 *  already started, not to a new one. Returns whether they were taken. */
export function typeInOpenPalette(text) {
    const palette = activePalette;
    if (!palette || !palette.state || !text) {
        return false;
    }
    const value = (palette.state.searchValue || "") + text;
    palette.state.searchValue = value;
    const input = palette.searchInputRef?.();
    if (input) {
        input.value = value;
        input.focus();
    }
    palette.debounceSearch(value);
    return true;
}

/** Set by the Enterprise home screen (prisma_global_search_enterprise). */
export function setFromHomeScreen(value) {
    isFromHomeScreen = Boolean(value);
}
/** A document shortcut on its own, such as "so". */
const SHORTCUT_PATTERN = /^[A-Za-z0-9_-]+$/;

/** Date pickers and popovers that the palette opens. */
function isPickerTarget(target) {
    return Boolean(target?.closest && (
        target.closest(".o_datetime_picker") ||
        target.closest(".o_popover") ||
        target.closest(".o_global_custom_date_wrapper") ||
        target.closest(".daterangepicker")
    ));
}

/** Trackers keep only the palette on screen, never a destroyed one. */
function trackPalette(palette) {
    activePalette = palette;
    setActivePalette(palette);
}

patch(CommandPalette.prototype, {
    setup() {
        super.setup();
        trackPalette(this);
        this.searchInputRef = this.inputRef;
        useListener(window, "touchmove", (ev) => {
            // Whoever scrolls is reading: the keyboard makes room.
            if (this.isPhone && this.listboxRef()?.contains(ev.target)) {
                this.searchInputRef()?.blur();
            }
        }, { passive: true });
        useListener(window, "keyup", (ev) => {
            const isTap = this.isShiftTap && ev.key === "Shift";
            this.isShiftTap = false;
            if (isTap && createKey.press === "shift") {
                this.createFromShortcut();
            }
        });
        // Clicks in a date picker or popover opened from the palette would close
        // its dialog. Listening only while the palette is there leaves the
        // widgets of the rest of Odoo alone.
        const keepPaletteOpen = (ev) => {
            if (isPickerTarget(ev.target)) {
                ev.stopPropagation();
            }
        };
        useListener(document, "pointerdown", keepPaletteOpen, { capture: true });
        useListener(document, "mousedown", keepPaletteOpen, { capture: true });
        onWillDestroy(() => {
            isFromHomeScreen = false;
            this.rememberSearch();
            if (activePalette === this) {
                trackPalette(null);
            }
        });
    },
    /** Nothing found: the only commands are added by other apps (Ask AI). */
    get onlyFallbackCommands() {
        const commands = this.state.commands || [];
        return Boolean(!this.state.isLoading && commands.length && ["default", "?"].includes(this.state.namespace)
            && (this.state.searchValue || "").trim().length >= minQueryLength
            && commands.every((command) => command.category === "app"));
    },
    get isPhone() {
        return this.env.services.ui.isSmall && hasTouch();
    },
    /** The long hint does not fit on a phone. */
    switchNamespace(namespace) {
        super.switchNamespace(namespace);
        if (this.env.services.ui.isSmall && ["default", "?"].includes(namespace)) {
            this.state.placeholder = _t("Search anything").toString();
        }
    },
    /** Odoo focuses the input after every search. On a phone that brings the
     *  keyboard back over the results of a filter or an earlier search. */
    async search(searchValue) {
        const input = this.searchInputRef?.();
        const isKeyboardAway = this.isPhone && input && document.activeElement !== input;
        if (!isKeyboardAway) {
            return super.search(searchValue);
        }
        input.focus = () => {};
        try {
            return await super.search(searchValue);
        } finally {
            delete input.focus;
        }
    },
    clearSearch() {
        this.rememberSearch();
        this.searchInputRef()?.focus();
        this.debounceSearch("");
    },
    /**
     * Banners and filter bars are commands only because the palette renders
     * nothing else. They must never take the selection: Enter has to open the
     * best result, not close the palette on a label.
     */
    async setCommands(namespace, options) {
        const providers = this.providersByNamespace[namespace];
        if (namespace === "/") {
            setPaletteFooterMode("menus");
        }
        if (["default", "?"].includes(namespace) && (options.searchValue || "").trim().length < minQueryLength) {
            // Too short to search: "no results" would be wrong, so the start
            // screen stays until there is enough to go on.
            options = { ...options, searchValue: "" };
        }
        if (!options.searchValue && ["default", "?"].includes(namespace)) {
            // The start screen is ours. Odoo's own commands (activities, debug
            // tools, buttons of the page) are found by typing their name.
            this.providersByNamespace[namespace] = providers.filter((provider) => provider.isGlobalSearch);
        }
        // Odoo asks the providers right away and only then waits.
        const isSet = super.setCommands(namespace, options);
        this.providersByNamespace[namespace] = providers;
        await isSet;
        const shown = `${namespace}${options.searchValue || ""}`;
        if (this.listboxRef() && shown !== this.shownSearch) {
            // Other results are read from the top.
            this.listboxRef().scrollTop = 0;
        }
        this.shownSearch = shown;
        this.groups = super.commandsByCategory;
        this.groupsOf = this.state.commands;
        const commands = this.state.commands || [];
        const index = commands.findIndex((command) => !command.isPassive);
        if (index > 0) {
            this.selectCommand(index);
        } else if (index < 0) {
            this.selectCommand(-1);
        }
    },
    selectCommandAndScrollTo(type) {
        const count = (this.state.commands || []).length;
        for (let step = 0; step < count; step++) {
            super.selectCommandAndScrollTo(type);
            if (!this.state.selectedCommand || !this.state.selectedCommand.isPassive) {
                return;
            }
        }
    },
    onCommandMouseEnter(index) {
        if (!this.state.commands[index].isPassive) {
            super.onCommandMouseEnter(index);
        }
    },
    onCommandClicked(event, index) {
        if (this.state.commands[index].isPassive) {
            event.preventDefault();
            return;
        }
        return super.onCommandClicked(event, index);
    },
    /** A command that is a search continues in the open palette. */
    async executeCommand(command) {
        if (command.query === undefined) {
            return super.executeCommand(command);
        }
        this.state.searchValue = command.query;
        await this.search(command.query);
    },
    /** Ctrl+Enter and Ctrl+Click. Commands with only an address, such as menus,
     *  are opened by Odoo itself. */
    async executeSelectedCommand(newTab) {
        await this.searchValuePromise;
        const command = this.state.selectedCommand;
        if (newTab && command && command.openInNewTab) {
            this.rememberSearch();
            return command.openInNewTab();
        }
        return super.executeSelectedCommand(newTab);
    },
    onKeyDown(ev) {
        this.isShiftTap = ev.key === "Shift" && !ev.repeat;
        const isCreate = ev.key === "Enter" && !ev.ctrlKey && !ev.metaKey && !ev.altKey && !ev.isComposing
            && createKey.press === (ev.shiftKey ? "shift+enter" : "enter");
        if (isCreate && SHORTCUT_PATTERN.test((this.state.searchValue || "").trim())) {
            ev.preventDefault();
            ev.stopPropagation();
            if (!ev.repeat) {
                this.createFromShortcut(() => this.executeSelectedCommand());
            }
            return;
        }
        if (ev.key === "Enter" && this.isPhone && !ev.isComposing) {
            // "Search" on the keyboard of a phone shows the results; a tap opens one.
            ev.preventDefault();
            ev.stopPropagation();
            this.searchInputRef()?.blur();
            return;
        }
        return super.onKeyDown(ev);
    },
    /** "so" and the create key open a new quotation; other text is left alone. */
    async createFromShortcut(otherwise = () => {}) {
        const query = (this.state.searchValue || "").trim();
        if (!SHORTCUT_PATTERN.test(query)) {
            return otherwise();
        }
        await this.searchValuePromise;
        const record = lastAnswer.query === query && lastAnswer.quickCreate;
        if (!record || activePalette !== this) {
            return otherwise();
        }
        return this.executeCommand(actionHandlers(this.env, record.action, record.model, record));
    },
    /** Keep what was searched when the user is done with it, not every letter. */
    rememberSearch() {
        const query = (this.state.searchValue || "").trim();
        if (this.state.namespace === "/" || query === this.rememberedQuery) {
            return;
        }
        if (isWorthRemembering(query)) {
            this.rememberedQuery = query;
            updateHistory("remember", query);
        } else if (query.length > 2 && lastFound && lastFound.query === query && !lastFound.found
                   && !(lastAnswer.query === query && lastAnswer.quickCreate)) {
            // Not offered again, but counted: what people miss is what to fix.
            this.rememberedQuery = query;
            updateHistory("note", query);
        }
    },
    /** Odoo forgets the groups as soon as the next search starts, which mixes up
     *  the results on screen until the answer comes. A list keeps its groups. */
    get commandsByCategory() {
        // Kept only while the next answer loads; other code (Odoo's Ask AI) may
        // change the commands after they were grouped.
        if (this.groups && (this.groupsOf === this.state.commands || this.state.isLoading)) {
            return this.groups;
        }
        return super.commandsByCategory;
    },
    async setCommandPaletteConfig(config) {
        // Odoo's home screen searches menus by putting "/" before what is typed;
        // ours searches records and menus. A "/" on its own asks for menus.
        if (config && /^\/./.test(config.searchValue || "")) {
            config = { ...config, searchValue: config.searchValue.slice(1).trim() };
        }
        if (config && config.FooterComponent) {
            config = { ...config, FooterComponent: SearchPaletteFooter };
        }
        return super.setCommandPaletteConfig(config);
    },
    processSearchValue(searchValue) {
        const res = super.processSearchValue(searchValue);
        if (res.namespace === "/") {
            // "//" used to be needed, so it keeps working.
            res.searchValue = res.searchValue.replace(/^\/+/, "");
        }
        return res;
    },
});

// "/" outside a text field opens the menu search. Barcode scanners type "/" too,
// within milliseconds of other keys.
const SCANNER_KEY_INTERVAL_MS = 150;

registry.category("services").add("global_search_slash", {
    dependencies: ["command", "ui"],
    start(env, { command, ui }) {
        let lastKeyAt = 0;
        browser.addEventListener("keydown", (ev) => {
            if (["Shift", "Control", "Alt", "Meta", "AltGraph"].includes(ev.key)) {
                return;
            }
            const isTyping = ev.timeStamp - lastKeyAt < SCANNER_KEY_INTERVAL_MS;
            lastKeyAt = ev.timeStamp;
            const target = ev.target;
            const isEditable = target && (target.isContentEditable
                || ["INPUT", "TEXTAREA", "SELECT", "IFRAME"].includes(target.tagName));
            if (
                ev.key !== "/" || ev.repeat || ev.ctrlKey || ev.metaKey || ev.altKey || ev.isComposing
                || ev.defaultPrevented || isTyping || isEditable || ui.activeElement !== document
            ) {
                return;
            }
            ev.preventDefault();
            command.openMainPalette({ searchValue: "/" });
        });
    },
});

// == Headings of the results, in their order

const commandCategoryRegistry = registry.category("command_categories");

// Wait for a pause in typing before asking the server, and say something useful
// when there is nothing to show.
const SEARCH_NAMESPACE_CONFIG = {
    debounceDelay: 180,
    emptyMessage: _t("No results. Try fewer words, or part of a name, number, phone, or email."),
    placeholder: _t("Search records, contacts, amounts, or type a shortcut like \"so 26\""),
};
const commandSetupRegistry = registry.category("command_setup");
for (const namespace of ["default", "?"]) {
    commandSetupRegistry.add(namespace, SEARCH_NAMESPACE_CONFIG, { force: true });
}

const CATEGORIES_CONFIG = [
    { key: "search_notice", name: _t("Search"), seq: 0 },
    { key: "app_menu", name: _t("Apps and Menus"), seq: 26 },
    { key: "intent_banner", name: _t("Intent Filter"), seq: 0 },
    { key: "previous_searches", name: _t("Previous Searches"), seq: 1 },
    { key: "recently_viewed", name: _t("Recently Viewed"), seq: 1 },
    { key: "work_scope", name: _t("Show"), seq: 0.5 },
    { key: "attention_approvals_mine", name: _t("Awaiting My Approval"), seq: 1.8 },
    { key: "attention_approvals", name: _t("Awaiting Approval"), seq: 1.9 },
    { key: "attention_operations", name: _t("Overdue Operations"), seq: 2 },
    { key: "attention_financials", name: _t("Overdue Financials"), seq: 2.1 },
    { key: "attention_closing", name: _t("Reconciliation and Closing"), seq: 2.2 },
    { key: "needs_attention", name: _t("Needs Attention"), seq: 2.3 },
    { key: "financials", name: _t("Financials"), seq: 3 },
    { key: "customer_hero", name: _t("Contact Profile"), seq: 5 },
    { key: "faceted_filter", name: _t("Filters"), seq: 6 },
    { key: "quick_create", name: _t("Quick Create"), seq: 7 },
    { key: "customer_disambiguation", name: _t("Matching Contacts"), seq: 8 },
    { key: "document_chain", name: _t("Transactional Flow"), seq: 9 },
    { key: "sales", name: _t("Sales Orders"), seq: 10 },
    { key: "invoice", name: _t("Invoices & Bills"), seq: 12 },
    { key: "inventory", name: _t("Transfers & Deliveries"), seq: 14 },
    { key: "manufacturing", name: _t("Manufacturing Orders"), seq: 16 },
    { key: "purchase", name: _t("Purchase Orders"), seq: 18 },
    { key: "customer", name: _t("Contacts"), seq: 20 },
    { key: "business_records", name: _t("Business Records"), seq: 25 },
];

for (const cat of CATEGORIES_CONFIG) {
    commandCategoryRegistry.add(cat.key, {
        namespace: "default",
        name: cat.name,
    }, { sequence: cat.seq, force: true });

    commandCategoryRegistry.add(`${cat.key}_find`, {
        namespace: "?",
        name: cat.name,
    }, { sequence: cat.seq, force: true });
}

// == Recently viewed records, by identifier only

let zeroQueryCache = null;
// Reports just chosen show at once.
onRpcResponse(({ detail }) => {
    if (detail.data?.params?.model === "global.search.financial.report") {
        zeroQueryCache = null;
    }
});
const RECENT_PREFIX = "odoo_enterprise_search_recent";
const RECENT_TTL_MS = 7 * 24 * 60 * 60 * 1000;

function getRecentIdentity() {
    const uid = user.userId;
    if (!uid) return null;
    const db = session.db || "unknown";
    const companies = [...getActiveCompanyIds()].sort((a, b) => a - b);
    const owner = `${RECENT_PREFIX}:${db}:${uid}:`;
    return { key: `${owner}${companies.join(",")}`, owner };
}

function clearForeignRecentKeys(owner) {
    // Other users of this browser, not this user's other company selections.
    for (let index = localStorage.length - 1; index >= 0; index--) {
        const key = localStorage.key(index);
        if (key && key.startsWith(`${RECENT_PREFIX}:`) && !key.startsWith(owner)) {
            localStorage.removeItem(key);
        }
    }
}

function getStoredRecentRecords() {
    try {
        const identity = getRecentIdentity();
        if (!identity) return [];
        clearForeignRecentKeys(identity.owner);
        const now = Date.now();
        const raw = localStorage.getItem(identity.key);
        const parsed = raw ? JSON.parse(raw) : [];
        const valid = parsed.filter(
            item => item && item.model && item.id && Number.isFinite(item.seen_at)
                && now - item.seen_at <= RECENT_TTL_MS
        );
        if (valid.length !== parsed.length) {
            localStorage.setItem(identity.key, JSON.stringify(valid));
        }
        return valid;
    } catch (error) {
        return [];
    }
}

function saveRecentRecord(item) {
    try {
        if (!item || !item.id || !item.model) return;
        const identity = getRecentIdentity();
        if (!identity) return;
        const stored = getStoredRecentRecords();
        const filtered = stored.filter(
            recent => !(recent.model === item.model && recent.id === item.id)
        );
        // Persist identifiers only. Display metadata is always re-fetched under
        // the current user's record rules before it can be rendered.
        filtered.unshift({ model: item.model, id: item.id, seen_at: Date.now() });
        localStorage.setItem(identity.key, JSON.stringify(filtered.slice(0, 10)));
        zeroQueryCache = null;
    } catch (error) {
        // Browser storage is optional; server-authorized recents remain available.
    }
}

setRecordOpenedHandler(saveRecentRecord);

// == Previous searches, kept per user on the server

// The fewest characters the server searches for; it is sent with the start screen.
let minQueryLength = 2;
let lastAnswer = { query: "", isUseful: false };

/** Only a search that found something is worth offering again. */
function isWorthRemembering(query) {
    return query.length > 2 && lastAnswer.query === query && lastAnswer.isUseful;
}

/** What the last search found, counted (without a name) when people stop there. */
let lastFound = null;

async function updateHistory(operation, query) {
    const params = { operation, query };
    if (["remember", "note"].includes(operation) && lastFound && lastFound.query === query) {
        params.found = lastFound.found;
        params.answered_as = lastFound.answeredAs;
    }
    try {
        await rpc("/prisma_global_search/history", params, { silent: true });
    } catch (error) {
        // A search that is not kept is no reason to interrupt anyone.
    }
    zeroQueryCache = null;
}

// == Opening records and lists

/** What a click, Ctrl+Click and a middle click do on a record. */
function recordHandlers(env, item) {
    return {
        action() {
            openRecord(env, item);
        },
        openInNewTab() {
            saveRecentRecord(item);
            browser.open(getRecordUrl(env, item), "_blank");
        },
    };
}

function openRecord(env, item) {
    saveRecentRecord(item);
    const targetMenu = activateModuleMenu(env, item.model, item);
    const isPartner = item.model === "res.partner";
    const breadcrumbName = (targetMenu && targetMenu.name) ? targetMenu.name : (item.model_label || _t("Record"));

    let actionDef = item.action;
    if (!actionDef || typeof actionDef !== "object" || !actionDef.type) {
        actionDef = {
            type: "ir.actions.act_window",
            name: breadcrumbName,
            res_model: item.model,
            res_id: item.id,
            views: [[false, "form"]],
            target: "current",
            context: isPartner ? { default_is_company: false } : {},
        };
    } else {
        actionDef = { ...actionDef };
        actionDef.res_id = item.id;
        if (!actionDef.name) {
            actionDef.name = breadcrumbName;
        }
    }
    env.services.action.doAction(actionDef, {
        clearBreadcrumbs: true,
        props: { resId: item.id },
    });
}

/** The same for lists and new documents, which have no address of their own. */
function actionHandlers(env, action, model, item) {
    return {
        action() {
            // The palette closes itself after a command.
            openAction(env, action, { model, item, close: false });
        },
        openInNewTab() {
            return openAction(env, action, { model, item, newTab: true });
        },
    };
}

/** What people work with in an app, by the module its menu comes from. */
const APP_MODELS = {
    sale: "sale.order", sale_management: "sale.order", account: "account.move", account_accountant: "account.move",
    stock: "stock.picking", purchase: "purchase.order", mrp: "mrp.production", contacts: "res.partner",
};

/** The kind of record on screen, or else of the open app. Its records come first. */
function getCurrentActiveModel(env) {
    const { action, menu } = env.services;
    const controller = action.currentController;
    const app = menu.getCurrentApp();
    return controller?.props?.resModel || controller?.action?.res_model || router.current?.model
        || APP_MODELS[(app?.xmlid || "").split(".")[0]] || null;
}

// == Asking the server

// Going back to a query typed seconds ago (backspace, filters) needs no request.
const SEARCH_CACHE_MS = 30 * 1000;
const SEARCH_CACHE_SIZE = 30;
const searchCache = new Map();

function getSearchContext(env) {
    return {
        current_model: getCurrentActiveModel(env),
        company_ids: getActiveCompanyIds(),
        recent: getStoredRecentRecords().map(({ model, id }) => ({ model, id })),
    };
}

async function fetchSearchResults(env, query) {
    const params = { query: (query || "").trim(), ...getSearchContext(env) };
    const key = JSON.stringify(params);
    const cached = searchCache.get(key);
    if (cached && Date.now() - cached.at < SEARCH_CACHE_MS) {
        return cached.data;
    }
    try {
        const data = await rpc(
            "/prisma_global_search/search",
            { ...params, limit: 25, include_chain: true },
            { silent: true }
        );
        if (data && data.success) {
            const corrected = (data.notices || []).find((notice) => notice.type === "corrected");
            lastFound = { query: params.query, found: data.total_count || 0, answeredAs: corrected?.query || null };
            searchCache.delete(key);
            searchCache.set(key, { at: Date.now(), data });
            if (searchCache.size > SEARCH_CACHE_SIZE) {
                searchCache.delete(searchCache.keys().next().value);
            }
        }
        return data || { success: false };
    } catch (e) {
        return { success: false };
    }
}

async function fetchZeroQueryPayload(env) {
    const params = getSearchContext(env);
    const key = JSON.stringify(params);
    if (zeroQueryCache && zeroQueryCache.key === key && Date.now() < zeroQueryCache.until) {
        return zeroQueryCache.data;
    }
    try {
        const data = (await rpc("/prisma_global_search/zero_query", params, { silent: true })) || {};
        if (data.success !== false) {
            minQueryLength = data.min_query_length || minQueryLength;
            zeroQueryCache = { key, data, until: Date.now() + (data.ttl || 0) * 1000 };
        }
        return data;
    } catch (e) {
        return {};
    }
}

// == Filters and the period

let activeFilters = { docType: null, creator: null };
let filteredQuery = "";
/** The days this user chose, as the server told us last. It applies them itself. */
let currentPeriod = null;

function resetActiveFilters() {
    activeFilters = { docType: null, creator: null };
}

function isPeriodChosen() {
    return Boolean(currentPeriod && currentPeriod.id !== "all");
}

/** Remember the period and show it everywhere. Returns whether that worked. */
async function selectPeriod(choice) {
    try {
        const answer = await rpc(
            "/prisma_global_search/period",
            { ...choice, company_ids: getActiveCompanyIds() }, { silent: true });
        if (!answer.success) return false;
        currentPeriod = answer.period;
    } catch (e) {
        return false;
    }
    zeroQueryCache = null;
    searchCache.clear();
    refreshActivePalette();
    return true;
}

function refreshActivePalette() {
    if (activePalette && activePalette.state) {
        activePalette.search(activePalette.state.searchValue || "");
        return;
    }
    const input = document.querySelector(".o_command_palette input");
    if (input) {
        input.dispatchEvent(new Event("input", { bubbles: true }));
    }
}

const getType = (record) => record.entity_type || record.model_label || _t("Other");

/** Type and person narrow the list on screen; the server applies the period.
 *  ``ignored`` leaves one filter out, to count its other values. */
function applyFacetedFilters(results, filters, ignored = null) {
    const { docType, creator } = filters;
    return results.filter((record) =>
        (ignored === "docType" || !docType || getType(record) === docType) &&
        (ignored === "creator" || !creator || record.owner_name === creator)
    );
}

/** Every value found, with its count under the other filters. */
function computeDynamicFacets(results, filters) {
    const countBy = (getValue, ignored) => {
        const counts = new Map(results.map(getValue).filter(Boolean).map((value) => [value, 0]));
        for (const value of applyFacetedFilters(results, filters, ignored).map(getValue).filter(Boolean)) {
            counts.set(value, counts.get(value) + 1);
        }
        return [...counts].map(([label, count]) => ({ label, count })).sort((a, b) => b.count - a.count);
    };
    const owners = countBy((record) => record.owner_name, "creator");
    return {
        entity_types: countBy(getType, "docType"),
        owners,
        hasOwners: owners.length > 1,
        totalCount: applyFacetedFilters(results, filters).length,
    };
}

/**
 * Apps and menus whose words start with every word typed, so "inventory" or
 * "sales teams" opens the screen as well as finding records.
 */
function findMenus(env, searchValue, limit = 4) {
    const words = normalizeText(searchValue).split(/\s+/).filter(Boolean);
    if (!words.length || searchValue.trim().length < 2) return [];
    const { apps, menuItems } = computeAppsAndMenuItems(env.services.menu.getMenuAsTree("root"));
    const starts = (text) => {
        const parts = normalizeText(text).split(/[^\p{L}\p{N}]+/u);
        return words.every((word) => parts.some((part) => part.startsWith(word)));
    };
    const query = words.join(" ");
    // "sale" means the Sales app; on the home screen so does "sal".
    const isExact = (menu) => {
        const label = normalizeText(menu.label);
        return label === query || Boolean(menu.isApp) && (
            label === `${query}s` || isFromHomeScreen && label.startsWith(query));
    };
    return [
        ...apps.filter((menu) => starts(menu.label)).map((menu) => ({ ...menu, isApp: true })),
        ...menuItems.filter((menu) => starts(menu.label)),
    ]
        // One word, such as "products", more often means records than the menu.
        .map((menu) => ({ ...menu, isExact: Boolean((menu.isApp || words.length > 1) && isExact(menu)) }))
        .sort((a, b) => Number(b.isExact) - Number(a.isExact))
        .slice(0, limit);
}

function normalizeText(text) {
    return (text || "").normalize("NFD").replace(/\p{M}/gu, "").toLowerCase().trim();
}

/** The icon file itself when there is one: the stored copy is missing on
 *  databases restored without their attachments. */
function getAppIcon(env, appId) {
    const { webIcon, webIconData } = env.services.menu.getMenu(appId) || {};
    const [first, second, background] = (webIcon || "").split(",");
    if (second && background === undefined) {
        return { iconSrc: `/${first}/${second}` };
    }
    // Apps made in Studio have a symbol in place of a file.
    return background === undefined ? { iconSrc: webIconData } : { icon: first };
}

function buildMenuCommand(env, menu, searchValue, namespace) {
    return {
        Component: AppMenuItem,
        props: {
            menu: {
                label: menu.label,
                parents: menu.parents,
                isApp: Boolean(menu.isApp),
                ...getAppIcon(env, menu.appID),
            },
        },
        category: getCategoryKey("app_menu", namespace === "?"),
        name: searchValue,
        href: menu.href,
        action() {
            env.services.menu.selectMenu(menu);
        },
    };
}

// == Commands for the results

function getCategoryKey(baseKey, isFindNamespace) {
    return isFindNamespace ? `${baseKey}_find` : baseKey;
}

function ensureConfiguredCategory(family, label) {
    const key = family || "business_records";
    if (!commandCategoryRegistry.contains(key)) {
        commandCategoryRegistry.add(key, {
            namespace: "default",
            name: label || _t("Business Records"),
        }, { sequence: 24, force: true });
    }
    const findKey = `${key}_find`;
    if (!commandCategoryRegistry.contains(findKey)) {
        commandCategoryRegistry.add(findKey, {
            namespace: "?",
            name: label || _t("Business Records"),
        }, { sequence: 24, force: true });
    }
}

function buildCommands(env, data, searchValue, namespace) {
    // The palette sorts by how well a command's name matches what was typed. The
    // server already ranked these results, so every name is the query itself:
    // equal scores keep the server's order.
    const commands = [];
    const isFindNamespace = namespace === "?";
    const partnerFocus = data.partner_focus;
    const chain = data.chain;
    const grouped = Object.values(data.grouped_results || {});
    const flatResults = data.results || [];

    for (const result of flatResults) {
        ensureConfiguredCategory(result.family, result.model_label);
    }
    for (const group of grouped) {
        ensureConfiguredCategory(group.family, group.label);
    }

    for (const notice of data.notices || []) {
        commands.push({
            Component: SearchNoticeItem,
            props: { notice },
            category: getCategoryKey("search_notice", isFindNamespace),
            name: searchValue,
            isPassive: true,
            action() {},
        });
    }

    // A question such as "overdue invoices"
    if (data.detected_intent) {
        const intentCatKey = getCategoryKey("intent_banner", isFindNamespace);
        commands.push({
            Component: IntentBannerItem,
            props: { intent: data.detected_intent },
            category: intentCatKey,
            name: searchValue,
            isPassive: true,
            action() {},
        });
    }

    // "so+"
    if (data.parsed_shorthand && data.parsed_shorthand.is_create_shortcut && flatResults.length > 0) {
        const cr = flatResults[0];
        const catKey = getCategoryKey("quick_create", isFindNamespace);
        setPaletteFooterMode("create");
        commands.push({
            Component: QuickCreateItem,
            props: { record: cr },
            category: catKey,
            name: searchValue,
            ...actionHandlers(env, cr.action, cr.model, cr),
        });
        return commands;
    }

    // Filters, when there is something to filter. A chosen period is always in sight, or nobody would know why a record is missing.
    if (isPeriodChosen() || !data.document_detail && flatResults.length > 1) {
        const dynamicFacets = computeDynamicFacets(flatResults, activeFilters);
        const filterCatKey = getCategoryKey("faceted_filter", isFindNamespace);
        commands.push({
            Component: FacetedFilterItem,
            props: {
                facets: dynamicFacets,
                period: currentPeriod || undefined,
                onPeriodSelect: selectPeriod,
                totalCount: dynamicFacets.totalCount,
                allCount: flatResults.length,
                activeFilters: activeFilters,
                onFilterChange(newFilters) {
                    activeFilters = { ...activeFilters, ...newFilters };
                    refreshActivePalette();
                },
            },
            category: filterCatKey,
            name: searchValue,
            isPassive: true,
            action() {},
        });
    }

    const displayedResults = applyFacetedFilters(flatResults, activeFilters);

    // The card of a contact, or a short list of contacts to choose from
    const hasNonCustomerFilter = Boolean(
        activeFilters.creator ||
        (activeFilters.docType && !["customer", "contact", "company", "vendor"].includes(activeFilters.docType.toLowerCase()))
    );

    if (partnerFocus && partnerFocus.has_match && !hasNonCustomerFilter) {
        if (partnerFocus.is_unique && partnerFocus.partner) {
            // Documents that are listed below as results are not repeated here.
            const listed = new Set(displayedResults.map((rec) => `${rec.model}_${rec.id}`));
            const partner = {
                ...partnerFocus.partner,
                recent_documents: (partnerFocus.partner.recent_documents || []).filter(
                    (doc) => !listed.has(`${doc.model}_${doc.id}`)
                ),
            };
            const catKey = getCategoryKey("customer_hero", isFindNamespace);
            commands.push({
                Component: CustomerGatewayItem,
                props: { partner: partner },
                category: catKey,
                name: searchValue,
                ...recordHandlers(env, { model: "res.partner", id: partner.id, action: partner.action }),
            });
        } else if (!partnerFocus.is_unique && partnerFocus.disambiguation && partnerFocus.disambiguation.length) {
            const catKey = getCategoryKey("customer_disambiguation", isFindNamespace);
            for (const p of partnerFocus.disambiguation) {
                commands.push({
                    Component: CustomerDisambiguationItem,
                    props: { partner: p },
                    category: catKey,
                    name: searchValue,
                    href: getRecordUrl(env, { model: "res.partner", id: p.id }),
                    ...recordHandlers(env, { model: "res.partner", id: p.id, action: p.action }),
                });
            }
        }
    }

    // The card of a document. The server sends it only when the query names one.
    const showInspector = Boolean(data.document_detail && !hasNonCustomerFilter && !activeFilters.docType);
    if (showInspector) {
        const catKey = getCategoryKey("document_chain", isFindNamespace);
        commands.push({
            Component: DocumentFocusedItem,
            props: {
                detail: data.document_detail,
                chain: chain,
            },
            category: catKey,
            name: searchValue,
            ...recordHandlers(env, {
                id: data.document_detail.id,
                model: data.document_detail.model,
                action: data.document_detail.action,
                model_label: data.document_detail.model_label,
                reference: data.document_detail.reference,
            }),
        });
    }

    // A record shown as a card above is not listed a second time.
    const shownAsCard = new Set();
    if (showInspector) {
        shownAsCard.add(`${data.document_detail.model}_${data.document_detail.id}`);
    }
    if (partnerFocus && partnerFocus.has_match && !hasNonCustomerFilter) {
        const cards = partnerFocus.is_unique ? [partnerFocus.partner] : partnerFocus.disambiguation || [];
        for (const partner of cards.filter(Boolean)) {
            shownAsCard.add(`res.partner_${partner.id}`);
        }
    }
    const recordsToDisplay = displayedResults.filter((rec) => !shownAsCard.has(`${rec.model}_${rec.id}`));

    if (!displayedResults.length && (activeFilters.docType || activeFilters.creator || isPeriodChosen())) {
        commands.push({
            Component: SearchNoticeItem,
            props: { notice: { type: "empty", text: isPeriodChosen()
                ? _t("Nothing found in this period. Choose \"All dates\" above to search everything.")
                : _t("Nothing matches these filters.") } },
            category: getCategoryKey("business_records", isFindNamespace),
            name: searchValue,
            isPassive: true,
            action() {},
        });
    }

    // The first row also draws the column titles, which are nothing to select.
    recordsToDisplay.forEach((rec, index) => {
        const catKey = getCategoryKey(rec.family || "business_records", isFindNamespace);
        commands.push({
            Component: BusinessRecordItem,
            props: {
                record: rec,
                isFirst: index === 0,
            },
            category: catKey,
            name: searchValue,
            href: getRecordUrl(env, rec),
            ...recordHandlers(env, rec),
        });
    });

    setPaletteFooterMode(
        showInspector && chain && (chain.nodes || []).length > 1 ? "document" : "records");

    // "View all", sent only where more was found than is on screen
    if (!activeFilters.docType && !activeFilters.creator) {
        for (const group of grouped) {
            commands.push({
                Component: ViewAllItem,
                props: {
                    label: group.label,
                    count: group.total_count,
                    hasMore: group.has_more,
                },
                category: getCategoryKey(group.family, isFindNamespace),
                name: searchValue,
                ...actionHandlers(env, group.action, group.action.res_model),
            });
        }
    }

    return commands;
}

// == Commands for the start screen

function buildZeroQueryCommands(env, payload, namespace) {
    const commands = [];
    const isFindNamespace = namespace === "?";

    for (const record of payload.recent_records || []) {
        ensureConfiguredCategory(record.family, record.model_label);
    }

    // Whose work, and which days
    const hasTiles = (payload.needs_attention || []).length;
    if (hasTiles || payload.period) {
        commands.push({
            Component: WorkScopeItem,
            props: {
                scope: hasTiles || isPeriodChosen() ? payload.scope || "mine" : undefined,
                period: payload.period || undefined,
                onPeriodSelect: selectPeriod,
                async onSelect(scope) {
                    await rpc("/prisma_global_search/scope", { scope }, { silent: true });
                    zeroQueryCache = null;
                    refreshActivePalette();
                },
            },
            category: getCategoryKey("work_scope", isFindNamespace),
            name: _t("Show"),
            isPassive: true,
            action() {},
        });
    }

    // Searches the user ran before
    for (const search of payload.searches || []) {
        commands.push({
            Component: PreviousSearchItem,
            props: {
                search,
                async onPin({ query, pinned }) {
                    await updateHistory(pinned ? "unpin" : "pin", query);
                    refreshActivePalette();
                },
                async onForget({ query }) {
                    await updateHistory("forget", query);
                    refreshActivePalette();
                },
            },
            category: getCategoryKey("previous_searches", isFindNamespace),
            name: search.query,
            query: search.query,
            action() {},
        });
    }

    // Records opened in this browser, then those the server knows of
    const storedRecents = getStoredRecentRecords();
    const backendRecents = payload.recent_records || [];
    const seenIds = new Set();
    const combinedRecents = [];
    const authorizedById = new Map(
        backendRecents.map(record => [`${record.model}_${record.id}`, record])
    );

    // Local storage contains identifiers only. Resolve them exclusively through
    // the server-authorized payload so stale or cross-user metadata is never shown.
    for (const hint of storedRecents) {
        const key = `${hint.model}_${hint.id}`;
        const authorized = authorizedById.get(key);
        if (authorized && !seenIds.has(key)) {
            seenIds.add(key);
            combinedRecents.push(authorized);
        }
    }
    for (const record of backendRecents) {
        const key = `${record.model}_${record.id}`;
        if (!seenIds.has(key)) {
            seenIds.add(key);
            combinedRecents.push(record);
        }
    }

    const recentCatKey = getCategoryKey("recently_viewed", isFindNamespace);
    const topRecents = combinedRecents.slice(0, env.services.ui.isSmall ? 3 : 6);
    if (topRecents.length > 0) {
        topRecents.forEach((rec, index) => {
            commands.push({
                Component: BusinessRecordItem,
                props: {
                    record: rec,
                    isFirst: index === 0,
                },
                category: recentCatKey,
                name: `${rec.reference} (${rec.entity_type || rec.model_label})`,
                href: getRecordUrl(env, rec),
                ...recordHandlers(env, rec),
            });
        });
    }

    // Work that waits, under the heading of each rule
    const needsAttentionAlerts = payload.needs_attention || [];
    if (needsAttentionAlerts.length > 0) {
        for (const alert of needsAttentionAlerts) {
            const isMine = alert.section === "approvals" && alert.scope === "mine";
            const section = `attention_${alert.section}${isMine ? "_mine" : ""}`;
            const attentionCatKey = getCategoryKey(
                commandCategoryRegistry.contains(section) ? section : "needs_attention", isFindNamespace);
            commands.push({
                Component: NeedsAttentionItem,
                props: { item: alert },
                category: attentionCatKey,
                name: `${alert.label} (${alert.count})`,
                ...actionHandlers(env, alert.action, alert.model),
            });
        }
    }

    // Key figures, sent only to those who may see the books
    for (const statement of payload.financials || []) {
        commands.push({
            Component: FinancialStatementItem,
            props: { statement },
            category: getCategoryKey("financials", isFindNamespace),
            name: statement.title,
            ...actionHandlers(
                env, statement.action, statement.kind === "action" ? statement.action.res_model : "account.move"),
        });
    }

    setPaletteFooterMode("records");

    return commands;
}

// == Registration

const commandProviderRegistry = registry.category("command_provider");

/** "help" offers administrators an email to the people who made the search, also when the
 *  search fails. Everyone else is sent to their administrator, who decides on it. */
function buildHelpCommands(env, searchValue, namespace) {
    const words = ["help", _t("help").toString(), "support", "ask for help"];
    if (!words.map(normalizeText).includes(normalizeText(searchValue))) return [];
    if (!user.isAdmin) {
        return [{
            Component: SearchNoticeItem,
            props: {
                notice: {
                    type: "info",
                    text: _t("Need help with the search? Ask your administrator. They can ask for help from the Global Search settings."),
                },
            },
            category: getCategoryKey("search_notice", namespace === "?"),
            name: searchValue,
            isPassive: true,
            action() {},
        }];
    }
    return [{
        Component: AppMenuItem,
        props: {
            menu: {
                label: _t("Ask for Help"),
                parents: _t("Write an email to get help with your search"),
                isApp: true,
                className: "o_global_help",
                icon: "fa-question-circle",
            },
        },
        category: getCategoryKey("app_menu", namespace === "?"),
        name: searchValue,
        action() {
            env.services.action.doAction("prisma_global_search.action_global_search_ask_help");
        },
    }];
}

async function provideSearchCommands(env, options, namespace) {
    const searchValue = (options.searchValue || "").trim();
    if (searchValue !== filteredQuery) {
        // Filters belong to one result list; a new query starts unfiltered.
        filteredQuery = searchValue;
        resetActiveFilters();
    }
    if (!searchValue) {
        const payload = await fetchZeroQueryPayload(env);
        currentPeriod = payload.period || currentPeriod;
        return buildZeroQueryCommands(env, payload, namespace);
    }
    const help = buildHelpCommands(env, searchValue, namespace);
    const data = await fetchSearchResults(env, searchValue);
    currentPeriod = data.period || currentPeriod;
    const isCreate = Boolean(data.parsed_shorthand && data.parsed_shorthand.is_create_shortcut);
    lastAnswer = {
        query: searchValue, quickCreate: data.quick_create, isUseful: Boolean(!isCreate && data.results && data.results.length),
    };
    if (!data.success) {
        // Never let a failure look like "no results".
        return [...help, {
            Component: SearchNoticeItem,
            props: {
                notice: {
                    type: "error",
                    text: _t("Search is unavailable right now. Check your connection and try again."),
                },
            },
            category: getCategoryKey("search_notice", namespace === "?"),
            name: searchValue,
            isPassive: true,
            action() {},
        }];
    }
    const commands = buildCommands(env, data, searchValue, namespace);
    if (namespace === "default" && !isCreate) {
        // The app itself is the best answer to its own name; other menus follow
        // the records.
        const menus = findMenus(env, searchValue);
        const toCommand = (menu) => buildMenuCommand(env, menu, searchValue, namespace);
        commands.unshift(...menus.filter((menu) => menu.isExact).map(toCommand));
        commands.push(...menus.filter((menu) => !menu.isExact).map(toCommand));
    }
    commands.unshift(...help);
    return commands;
}

commandProviderRegistry.add("global_search_default", {
    namespace: "default",
    isGlobalSearch: true,
    provide: (options = {}) => provideSearchCommands(useEnv(), options, "default"),
}, { force: true });

commandProviderRegistry.add("global_search_records", {
    namespace: "?",
    isGlobalSearch: true,
    provide: (options = {}) => provideSearchCommands(useEnv(), options, "?"),
}, { force: true });
