import { Component, onMounted, onWillUnmount, onWillUpdateProps, proxy, signal, t, useProps } from "@odoo/owl";
import { iconName } from "./icons";
import { useService } from "@web/core/utils/hooks";
import { openActionInNewTab, recordUrl, rpc, user } from "./compat";
import { session } from "@web/session";
import { DateTimeInput } from "@web/core/datetime/datetime_input";
import { _t } from "@web/core/l10n/translation";
import { browser } from "@web/core/browser/browser";
import { isMacOS } from "@web/core/browser/feature_detection";
import { strftimeToLuxonFormat } from "@web/core/l10n/dates";
import { localization } from "@web/core/l10n/localization";

let openPalette = null;

export function setActivePalette(palette) {
    openPalette = palette;
}

let onRecordOpened = () => {};

/** Called with the model and id of every record opened from a card. */
export function setRecordOpenedHandler(handler) {
    onRecordOpened = handler;
}

/** Close the palette after a button inside a result card started an action. */
function closeActivePalette() {
    if (openPalette) {
        openPalette.props.close();
    }
}

/**
 * Companies ticked in the company switcher. JSON routes do not receive them on
 * their own, unlike ORM calls.
 */
export function getActiveCompanyIds() {
    const fromContext = user.context && user.context.allowed_company_ids;
    return [...(fromContext || (user.activeCompanies || []).map((company) => company.id))];
}

/** Props that the palette passes to every command. */
const COMMAND_PROPS = {
    name: t.string().optional(),
    searchValue: t.string().optional(),
    executeCommand: t.function().optional(),
    slots: t.object().optional(),
    hotkey: t.string().optional(),
    hotkeyOptions: t.string().optional(),
};

/** Odoo's own badge colours, as its list views use them. */
export function badgeClass(tone) {
    return `badge rounded-pill text-bg-${!tone || tone === "muted" ? "300" : tone}`;
}

function stop(ev) {
    if (ev) {
        ev.stopPropagation();
        ev.preventDefault();
    }
}

/** What follows a document shortcut to create a record: a key to press, or text. */
export const createKey = { press: "", text: "+", ...session.global_search_create };

/** Ctrl, or Cmd on a Mac: the key that opens links in a new tab. */
export function wantsNewTab(ev) {
    return Boolean(ev && (isMacOS() ? ev.metaKey : ev.ctrlKey));
}

/** Address of a record, inside the app it belongs to. */
export function getRecordUrl(env, record) {
    const { model, id } = record;
    const menu = findModuleMenu(env, model, record);
    return recordUrl({
        model, resId: id, ...(menu && menu.appID ? { menu_id: menu.appID } : {}),
    });
}

/**
 * Run an action from a result, in a new tab if the user held Ctrl. The palette
 * then stays open, so several results can be opened one after the other.
 */
export async function openAction(env, action, { model, item = {}, newTab = false, close = true } = {}) {
    if (action.res_id && action.res_model) {
        onRecordOpened({ model: action.res_model, id: action.res_id });
    }
    if (newTab) {
        const id = action.res_id;
        if (id && action.res_model) {
            browser.open(getRecordUrl(env, { ...item, model: action.res_model, id }), "_blank");
            return;
        }
        // The new tab starts with a copy of this tab's session storage, which is
        // where Odoo looks up the app to show.
        const menu = findModuleMenu(env, model || action.res_model, item);
        const storedMenu = browser.sessionStorage.getItem("menu_id");
        if (menu && menu.appID) {
            browser.sessionStorage.setItem("menu_id", menu.appID);
        }
        try {
            await openActionInNewTab(env, action, menu && menu.appID);
        } finally {
            if (storedMenu === null) {
                browser.sessionStorage.removeItem("menu_id");
            } else {
                browser.sessionStorage.setItem("menu_id", storedMenu);
            }
        }
        return;
    }
    if (model) {
        activateModuleMenu(env, model, item);
    }
    env.services.action.doAction(action, { clearBreadcrumbs: true });
    if (close) {
        closeActivePalette();
    }
}

function formAction(model, id, name) {
    return {
        type: "ir.actions.act_window",
        name,
        res_model: model,
        res_id: id,
        views: [[false, "form"]],
        target: "current",
    };
}

/** App icon, or a plain symbol when the app has none or it fails to load. */
export class AppIcon extends Component {
    static template = "prisma_global_search.AppIcon";
    iconName = iconName;
    props = useProps({
        src: t.any().optional(),
        icon: t.string().optional(),
        class: t.string().optional(""),
    });

    setup() {
        this.state = proxy({ failedSrc: null });
    }

    get showImage() {
        return Boolean(this.props.src && this.props.src !== this.state.failedSrc);
    }

    onError() {
        this.state.failedSrc = this.props.src;
    }
}

/** One record in a list laid out like Odoo's own list views. */
export class BusinessRecordItem extends Component {
    static template = "prisma_global_search.BusinessRecordItem";
    iconName = iconName;
    static components = { AppIcon };
    props = useProps({
        record: t.object(),
        isFirst: t.boolean().optional(),
        ...COMMAND_PROPS,
    });

    setup() {
        this.badgeClass = badgeClass;
    }

    /** Text split around the part that matched, for highlighting. */
    split(text, start, end) {
        return [
            { text: text.slice(0, start), matched: false },
            { text: text.slice(start, end), matched: true },
            { text: text.slice(end), matched: false },
        ].filter((part) => part.text);
    }

    getMatchParts(value, rowSlot) {
        const text = String(value ?? "");
        const reason = this.props.record.match_reason;
        const slot = this.matchSlot;
        const start = slot === rowSlot && reason.matched_text
            ? text.toLocaleLowerCase().indexOf(reason.matched_text.toLocaleLowerCase())
            : -1;
        return start < 0
            ? [{ text, matched: false }]
            : this.split(text, start, start + reason.matched_text.length);
    }

    /** The column that already shows the matched text, if any. */
    get matchSlot() {
        const reason = this.props.record.match_reason;
        if (!reason) {
            return null;
        }
        if (reason.row_slot) {
            return reason.row_slot;
        }
        const shows = (text) => (text || "").toLocaleLowerCase()
            .includes((reason.matched_text || "").toLocaleLowerCase());
        const { reference } = this.props.record;
        if (reference && reference.includes(reason.value) && shows(reference)) {
            return "reference";
        }
        return this.name.includes(reason.value) && shows(this.name) ? "name" : null;
    }

    get reasonParts() {
        const reason = this.props.record.match_reason;
        if (!reason || typeof reason.value !== "string" || this.matchSlot) {
            return [];
        }
        const start = Math.max(0, Math.min(reason.value.length, reason.start));
        const end = Math.max(start, Math.min(reason.value.length, reason.end));
        return this.split(reason.value, start, end);
    }

    get matchLabel() {
        const reason = this.props.record.match_reason;
        return reason ? _t("Matched on %s", reason.field_label) : "";
    }

    /** The other text of a document, such as the customer's own reference. */
    get referenceTitle() {
        const { reference, secondary_reference } = this.props.record;
        const isExtra = secondary_reference && secondary_reference !== reference && secondary_reference !== this.name;
        return isExtra ? `${reference} · ${secondary_reference}` : reference;
    }

    get type() {
        return this.props.record.entity_type || this.props.record.model_label || "";
    }

    /** The contact, or the full name when a record has none: a product is more
     *  than its code. */
    get name() {
        const { partner_name, display_name, reference } = this.props.record;
        const name = partner_name || display_name || "";
        return (reference || "").includes(name) ? "" : name;
    }

    /** Only a date that is configured to be shown; when a record without one was
     *  created answers nothing. */
    get date() {
        const { date_formatted, model } = this.props.record;
        return model === "res.partner" ? "" : date_formatted || "";
    }
}

/** The menu whose app a record is opened in, by its id: names are translated. Models
 *  that are not listed open in the first menu that shows them. */
const MODEL_MENUS = {
    "account.move": "account.menu_action_move_out_invoice_type",
    "sale.order": "sale.menu_sale_order",
    "purchase.order": "purchase.menu_purchase_form_action",
    "stock.picking": "stock.menu_stock_root",
    "mrp.production": "mrp.menu_mrp_production_action",
    "res.partner": "contacts.res_partner_menu_contacts",
    "product.product": "stock.product_product_menu",
    "product.template": "stock.menu_product_variant_config_stock",
    "crm.lead": "crm.crm_menu_leads",
    "hr.employee": "hr.menu_hr_employee_user",
    "project.task": "project.menu_project_management_all_tasks",
};
const BILLS_MENU = "account.menu_action_move_in_invoice_type";

function findModuleMenu(env, model, item = {}) {
    const menus = env.services.menu.getAll();
    const xmlid = (item.move_type || "").startsWith("in_") ? BILLS_MENU : MODEL_MENUS[model];
    return (xmlid && menus.find((menu) => menu.xmlid === xmlid))
        || menus.find((menu) => menu.actionModel === model) || null;
}

/** Show the menus of the app that a record belongs to, wherever the search was opened. */
export function activateModuleMenu(env, model, item = {}) {
    const menu = findModuleMenu(env, model, item);
    if (menu) {
        env.services.menu.setCurrentMenu(menu);
    }
    return menu;
}

/** The contact a query names: details, totals, and latest documents. */
export class CustomerGatewayItem extends Component {
    static template = "prisma_global_search.CustomerGatewayItem";
    iconName = iconName;
    props = useProps({
        partner: t.object(),
        ...COMMAND_PROPS,
    });

    setup() {
        this.badgeClass = badgeClass;
    }

    /** Only counts that lead somewhere, as buttons like those on Odoo's forms. */
    get statButtons() {
        const { counts = {}, values = {} } = this.props.partner;
        return [
            { key: "quotations", icon: "fa-pencil-square-o", label: _t("Quotations") },
            { key: "sale_orders", icon: "fa-usd", label: _t("Sales Orders"), value: values.sale_orders },
            { key: "invoices", icon: "fa-pencil-square-o", label: _t("Invoices"), value: values.invoices },
            { key: "deliveries", icon: "fa-truck", label: _t("Open Deliveries") },
            { key: "purchases", icon: "fa-credit-card", label: _t("Purchases"), value: values.purchases },
            { key: "vendor_bills", icon: "fa-file-text-o", label: _t("Vendor Bills"), value: values.vendor_bills },
            { key: "payments", icon: "fa-money", label: _t("Payments") },
        ]
            .filter(({ key }) => counts[key] > 0)
            .map((button) => ({ ...button, count: counts[button.key] }));
    }

    phoneLink(number) {
        return `tel:${number.replace(/[^+\d]/g, "")}`;
    }

    get roles() {
        const { is_company, is_customer, is_supplier } = this.props.partner;
        return [
            is_company ? _t("Company") : _t("Individual"),
            is_customer && _t("Customer"),
            is_supplier && _t("Vendor"),
        ].filter(Boolean);
    }

    openShortcut(ev, shortcutKey) {
        stop(ev);
        const SHORTCUT_MODELS = {
            contacts: "res.partner",
            quotations: "sale.order",
            sale_orders: "sale.order",
            invoices: "account.move",
            vendor_bills: "account.move",
            deliveries: "stock.picking",
            purchases: "purchase.order",
            payments: "account.payment",
        };
        const action = this.props.partner.shortcuts && this.props.partner.shortcuts[shortcutKey];
        if (action) {
            openAction(this.env, action, { model: SHORTCUT_MODELS[shortcutKey], newTab: wantsNewTab(ev) });
        }
    }

    openPartner(ev) {
        this.openContact(ev, this.props.partner.id);
    }

    openContact(ev, id) {
        stop(ev);
        openAction(this.env, {
            ...formAction("res.partner", id, _t("Contacts")),
            context: { default_is_company: false },
        }, { model: "res.partner", newTab: wantsNewTab(ev) });
    }

    openPartnerLedger(ev) {
        stop(ev);
        const action = this.props.partner.partner_ledger_action || {
            type: "ir.actions.act_window",
            name: _t("Partner Ledger"),
            res_model: "account.move.line",
            views: [[false, "list"], [false, "form"]],
            domain: [["partner_id", "=", this.props.partner.id]],
            target: "current",
        };
        openAction(this.env, action, { model: "account.move.line", newTab: wantsNewTab(ev) });
    }

    openDoc(ev, doc) {
        stop(ev);
        openAction(this.env, doc.action, { model: doc.model, item: doc, newTab: wantsNewTab(ev) });
    }
}

function openNode(env, ev, node) {
    stop(ev);
    const action = node.action || formAction(node.model, node.res_id, node.model_label || _t("Record"));
    openAction(env, action, { model: node.model, item: node, newTab: wantsNewTab(ev) });
}

/** The document a query names: key facts, its transaction flow, and lines. */
export class DocumentFocusedItem extends Component {
    static template = "prisma_global_search.DocumentFocusedItem";
    iconName = iconName;
    static components = { AppIcon };
    props = useProps({
        detail: t.object(),
        chain: t.object().optional(),
        ...COMMAND_PROPS,
    });

    setup() {
        this.actionService = useService("action");
        this.badgeClass = badgeClass;
        this.state = proxy({
            activeNodeIndex: null,
            activeDetail: null,
            isRunningAction: false,
            cachedDetails: {},
            isLoadingDetail: false,
        });

        this.root = signal.ref();
        this._onKeyDown = this.onKeyDown.bind(this);
        onMounted(() => {
            window.addEventListener("keydown", this._onKeyDown, true);
        });
        onWillUnmount(() => {
            window.removeEventListener("keydown", this._onKeyDown, true);
        });
    }

    get currentDetail() {
        return this.state.activeDetail || this.props.detail || {};
    }

    get stages() {
        const nodes = (this.props.chain && this.props.chain.nodes) || [];
        const { model, id, res_id } = this.currentDetail;
        return ((this.props.chain && this.props.chain.stages) || []).map((stage) => ({
            ...stage,
            nodes: (stage.nodes || []).map((node) => {
                const index = nodes.findIndex((n) => n.model === node.model && n.res_id === node.res_id);
                return {
                    // The top-level nodes carry the enriched status and icon.
                    ...node,
                    ...nodes[index],
                    index,
                    isShown: node.model === model && node.res_id === (id || res_id),
                };
            }),
        }));
    }

    /** Receipts, deliveries and manufacturing orders of a product, lot or package. */
    get relatedStages() {
        const stages = new Map();
        for (const node of this.currentDetail.related_documents || []) {
            stages.set(node.label, [...(stages.get(node.label) || []), node]);
        }
        return [...stages].map(([label, nodes]) => ({ label, nodes }));
    }

    get lineCount() {
        const { total_lines, line_items } = this.currentDetail;
        return total_lines || (line_items || []).length;
    }

    async selectNode(ev, index) {
        stop(ev);
        const nodes = (this.props.chain && this.props.chain.nodes) || [];
        if (index === null || index === undefined || index < 0 || index >= nodes.length) return;
        this.state.activeNodeIndex = index;
        const node = nodes[index];
        if (!node) return;

        if (this.props.detail && node.model === this.props.detail.model && (node.res_id === this.props.detail.id || node.res_id === this.props.detail.res_id)) {
            this.state.activeDetail = this.props.detail;
            return;
        }

        const cacheKey = `${node.model}_${node.res_id}`;
        if (this.state.cachedDetails[cacheKey]) {
            this.state.activeDetail = this.state.cachedDetails[cacheKey];
            return;
        }

        this.state.isLoadingDetail = true;
        try {
            const res = await rpc("/prisma_global_search/document_details", {
                model: node.model,
                res_id: node.res_id,
                company_ids: getActiveCompanyIds(),
            });
            if (res && res.success && res.detail) {
                this.state.cachedDetails[cacheKey] = res.detail;
                this.state.activeDetail = res.detail;
            } else {
                this.showNodeSummary(node, cacheKey);
            }
        } catch (e) {
            this.showNodeSummary(node, cacheKey);
        } finally {
            this.state.isLoadingDetail = false;
        }
    }

    /** What the chain already knows, when the full preview is unavailable. */
    showNodeSummary(node, cacheKey) {
        const fallbackDetail = {
            model: node.model,
            res_id: node.res_id,
            id: node.res_id,
            reference: node.reference,
            model_label: node.model_label,
            partner_name: node.partner_name,
            partner_id: node.partner_id,
            status_label: node.status_label,
            status_tone: node.status_tone,
            amount_total: node.amount,
            line_items: [],
            action: node.action,
        };
        this.state.cachedDetails[cacheKey] = fallbackDetail;
        this.state.activeDetail = fallbackDetail;
    }

    async onKeyDown(ev) {
        const nodes = (this.props.chain && this.props.chain.nodes) || [];
        // The listener is on the window, so act only while this card is the
        // selected command and the user is typing in the palette. Left and Right
        // keep moving the text cursor until Tab has entered the flow.
        const command = this.root() && this.root().closest(".o_command");
        const isSelected = Boolean(command && command.classList.contains("focused"));
        const inPalette = Boolean(ev.target && ev.target.closest && ev.target.closest(".o_command_palette_search"));
        if (!nodes.length || !isSelected || !inPalette || ev.altKey || ev.isComposing) {
            return;
        }
        // Ctrl+Enter opens in a new tab; every other Ctrl combination is not ours.
        if ((ev.ctrlKey || ev.metaKey) && !(ev.key === "Enter" && wantsNewTab(ev))) {
            return;
        }
        if (["ArrowLeft", "ArrowRight"].includes(ev.key) && this.state.activeNodeIndex === null) {
            return;
        }

        if (ev.key === "Tab") {
            ev.preventDefault();
            ev.stopPropagation();
            let newIdx = 0;
            if (ev.shiftKey) {
                if (this.state.activeNodeIndex === null || this.state.activeNodeIndex === 0) {
                    newIdx = nodes.length - 1;
                } else {
                    newIdx = this.state.activeNodeIndex - 1;
                }
            } else {
                if (this.state.activeNodeIndex === null || this.state.activeNodeIndex === nodes.length - 1) {
                    newIdx = 0;
                } else {
                    newIdx = this.state.activeNodeIndex + 1;
                }
            }
            await this.selectNode(null, newIdx);
        } else if (ev.key === "ArrowRight") {
            ev.preventDefault();
            ev.stopPropagation();
            let newIdx = 0;
            if (this.state.activeNodeIndex !== null) {
                newIdx = (this.state.activeNodeIndex + 1) % nodes.length;
            }
            await this.selectNode(null, newIdx);
        } else if (ev.key === "ArrowLeft") {
            ev.preventDefault();
            ev.stopPropagation();
            let newIdx = nodes.length - 1;
            if (this.state.activeNodeIndex !== null) {
                newIdx = (this.state.activeNodeIndex - 1 + nodes.length) % nodes.length;
            }
            await this.selectNode(null, newIdx);
        } else if (ev.key === "Enter") {
            ev.preventDefault();
            ev.stopPropagation();
            if (this.state.activeNodeIndex !== null && nodes[this.state.activeNodeIndex]) {
                this.openChainNode(ev, nodes[this.state.activeNodeIndex]);
            } else {
                this.openPrimaryDocument(ev);
            }
        }
    }

    openPrimaryDocument(ev) {
        stop(ev);
        const detail = this.currentDetail;
        const action = detail.action
            || formAction(detail.model, detail.id || detail.res_id, detail.model_label || _t("Record"));
        openAction(this.env, action, { model: detail.model, item: detail, newTab: wantsNewTab(ev) });
    }

    openChainNode(ev, node) {
        openNode(this.env, ev, node);
    }

    get quickActions() {
        return (this.currentDetail.quick_actions || []).filter((action) => action.id !== "open_form");
    }

    /**
     * Run a server-described action. Either a complete client action, or the name
     * of the button method that Odoo's own form calls, so mail templates, wizards
     * and access checks are the standard ones.
     */
    async runQuickAction(ev, quickAction) {
        stop(ev);
        if (this.state.isRunningAction) return;
        this.state.isRunningAction = true;
        const detail = this.currentDetail;
        try {
            let action = quickAction.action;
            if (!action && quickAction.method) {
                action = await this.env.services.orm.call(
                    detail.model, quickAction.method, [[detail.id || detail.res_id]]
                );
            }
            if (action && typeof action === "object") {
                this.actionService.doAction(action);
                closeActivePalette();
            }
        } finally {
            this.state.isRunningAction = false;
        }
    }

}

/** One of several contacts that match the query equally well. */
export class CustomerDisambiguationItem extends Component {
    static template = "prisma_global_search.CustomerDisambiguationItem";
    iconName = iconName;
    props = useProps({
        partner: t.object(),
        ...COMMAND_PROPS,
    });

    get location() {
        const { city, country } = this.props.partner;
        return [city, country].filter(Boolean).join(", ");
    }
}

/** Opens the complete list when the palette shows only part of it. */
export class ViewAllItem extends Component {
    static template = "prisma_global_search.ViewAllItem";
    iconName = iconName;
    props = useProps({
        label: t.string(),
        count: t.number(),
        hasMore: t.boolean().optional(),
        ...COMMAND_PROPS,
    });

    get count() {
        return `${this.props.count}${this.props.hasMore ? "+" : ""}`;
    }
}

/** Answer to "so+": create a document without searching. */
export class QuickCreateItem extends Component {
    static template = "prisma_global_search.QuickCreateItem";
    iconName = iconName;
    static components = { AppIcon };
    props = useProps({
        record: t.object(),
        ...COMMAND_PROPS,
    });
}

/** The days that the start screen and every search show. */
export class PeriodPicker extends Component {
    static template = "prisma_global_search.PeriodPicker";
    iconName = iconName;
    static components = { DateTimeInput };
    props = useProps({
        period: t.object(),
        onSelect: t.function(),
    });

    setup() {
        this.state = proxy({ id: this.props.period.id });
        onWillUpdateProps(({ period }) => {
            this.state.id = period.id;
        });
    }

    /** The company's format, as in the results; the user's own if unknown. */
    get dateFormat() {
        const { date_format } = this.props.period;
        return (date_format && strftimeToLuxonFormat(date_format)) || localization.dateFormat;
    }

    dateValue(name) {
        const value = this.props.period[name];
        return value ? luxon.DateTime.fromISO(value) : false;
    }

    async onChange(ev) {
        const previous = this.state.id;
        this.state.id = ev.target.value;
        // Custom dates start from the days on screen, and search once one changes.
        if (this.state.id !== "custom" && !(await this.props.onSelect({ period: this.state.id }))) {
            this.state.id = previous;
        }
    }

    /** ``name`` is date_from or date_to; either end may stay open. */
    onDateChange(name, value) {
        const day = value && typeof value.toISODate === "function" ? value.toISODate() : null;
        const { date_from, date_to } = this.props.period;
        if (day !== (this.props.period[name] || null)) {
            this.props.onSelect({ period: "custom", date_from, date_to, [name]: day });
        }
    }

    /** Enter and the arrows belong to the field here, not to the list of results. */
    onKeydown(ev) {
        if (!["Escape", "Tab"].includes(ev.key)) {
            ev.stopPropagation();
        }
    }
}

/** Mine, Team or All, for every tile of the start screen, and the period for all of it. */
export class WorkScopeItem extends Component {
    static template = "prisma_global_search.WorkScopeItem";
    iconName = iconName;
    static components = { PeriodPicker };
    props = useProps({
        scope: t.string().optional(),
        onSelect: t.function(),
        period: t.object().optional(),
        onPeriodSelect: t.function(),
        ...COMMAND_PROPS,
    });

    setup() {
        // The choice shows at once; the tiles follow when they are counted.
        this.state = proxy({ scope: this.props.scope });
        this.options = [
            { id: "mine", label: _t("Mine"), title: _t("Work you are responsible for") },
            { id: "team", label: _t("Team"), title: _t("Work of your sales team and of people who report to you") },
            { id: "all", label: _t("All"), title: _t("Everything you may open") },
        ];
    }

    async select(ev, scope) {
        stop(ev);
        if (scope === this.state.scope) return;
        const previous = this.state.scope;
        this.state.scope = scope;
        try {
            await this.props.onSelect(scope);
        } catch (error) {
            this.state.scope = previous;
        }
    }
}

/** Documents that wait for someone: how many, what they are worth, how old. */
export class NeedsAttentionItem extends Component {
    static template = "prisma_global_search.NeedsAttentionItem";
    iconName = iconName;
    static components = { AppIcon };
    props = useProps({
        item: t.object(),
        ...COMMAND_PROPS,
    });

    setup() {
        this.badgeClass = badgeClass;
    }

    /** "AED 82,400 · oldest 63 days" */
    get facts() {
        return [this.props.item.value_label, this.props.item.age_label].filter(Boolean).join(" · ");
    }

    get emptyLabel() {
        return this.props.item.scope === "team" ? _t("Nothing for your team") : _t("Nothing for you");
    }

    openUnassigned(ev) {
        stop(ev);
        const { unassigned, model } = this.props.item;
        openAction(this.env, unassigned.action, { model, newTab: wantsNewTab(ev) });
    }
}

/** Key figures as a small statement, or a tile; opens the report. */
export class FinancialStatementItem extends Component {
    static template = "prisma_global_search.FinancialStatementItem";
    iconName = iconName;
    static components = { AppIcon };
    props = useProps({
        statement: t.object(),
        ...COMMAND_PROPS,
    });
}

/** Says that the query was understood as a saved filter. */
export class IntentBannerItem extends Component {
    static template = "prisma_global_search.IntentBannerItem";
    iconName = iconName;
    props = useProps({
        intent: t.object(),
        ...COMMAND_PROPS,
    });
}

/**
 * One line saying how the results differ from what was typed: a corrected
 * spelling, a wider search, or areas that could not be searched.
 */
export class SearchNoticeItem extends Component {
    static template = "prisma_global_search.SearchNoticeItem";
    iconName = iconName;
    props = useProps({
        notice: t.object(),
        ...COMMAND_PROPS,
    });

    get icon() {
        return {
            corrected: "fa-magic",
            widened: "fa-expand",
            partial: "fa-search-minus",
            incomplete: "fa-clock-o",
            error: "fa-exclamation-triangle",
            filter: "fa-filter",
            empty: "fa-filter",
        }[this.props.notice.type] || "fa-info-circle";
    }
}

/** An app or menu whose name matches the query. */
export class AppMenuItem extends Component {
    static template = "prisma_global_search.AppMenuItem";
    iconName = iconName;
    static components = { AppIcon };
    props = useProps({
        menu: t.object(),
        ...COMMAND_PROPS,
    });
}

/** A search the user ran before. */
export class PreviousSearchItem extends Component {
    static template = "prisma_global_search.PreviousSearchItem";
    iconName = iconName;
    props = useProps({
        search: t.object(),
        onPin: t.function(),
        onForget: t.function(),
        ...COMMAND_PROPS,
    });

    get pinLabel() {
        return this.props.search.pinned ? _t("Stop keeping this search") : _t("Keep this search");
    }

    togglePin(ev) {
        stop(ev);
        this.props.onPin(this.props.search);
    }

    forget(ev) {
        stop(ev);
        this.props.onForget(this.props.search);
    }
}

// The palette mounts its commands anew for every search, so whether the extra
// filters are open lives outside the component.
const filterBar = proxy({ isOpen: false });

/** Narrow the results by type and period, and on request by responsible person. */
export class FacetedFilterItem extends Component {
    static template = "prisma_global_search.FacetedFilterItem";
    iconName = iconName;
    static components = { PeriodPicker };
    props = useProps({
        facets: t.object(),
        totalCount: t.number(),
        period: t.object().optional(),
        onPeriodSelect: t.function(),
        allCount: t.number().optional(),
        activeFilters: t.object(),
        onFilterChange: t.function(),
        ...COMMAND_PROPS,
    });

    setup() {
        this.filterBar = filterBar;
    }

    get hasActiveFilters() {
        return Boolean(this.props.activeFilters.docType || this.props.activeFilters.creator);
    }

    get isOpen() {
        return this.filterBar.isOpen || Boolean(this.props.activeFilters.creator);
    }

    chipClass(isActive) {
        return `btn btn-sm o_global_chip ${isActive ? "active" : ""}`;
    }

    toggle(ev) {
        stop(ev);
        this.filterBar.isOpen = !this.isOpen;
    }

    /** Clicking the chosen value again clears it. */
    setFilter(ev, name, value) {
        stop(ev);
        const isSame = this.props.activeFilters[name] === value;
        this.props.onFilterChange({ [name]: isSame ? null : value });
    }

    resetFilters(ev) {
        stop(ev);
        this.filterBar.isOpen = false;
        this.props.onFilterChange({ docType: null, creator: null });
    }
}

const paletteFooter = proxy({ mode: "records" });

/** Tell the footer which keys matter for what is on screen. */
export function setPaletteFooterMode(mode) {
    paletteFooter.mode = mode;
}

/** Keyboard hints below the results. */
export class SearchPaletteFooter extends Component {
    static template = "prisma_global_search.SearchPaletteFooter";
    iconName = iconName;
    props = useProps();

    setup() {
        this.footer = paletteFooter;
    }

    get hints() {
        const open = { keys: ["↵"], label: _t("Open") };
        const newTab = { keys: [isMacOS() ? "⌘" : "Ctrl", "↵"], label: _t("New tab") };
        const menus = { keys: ["/"], label: _t("Menus") };
        const move = { keys: ["↑", "↓"], label: _t("Navigate") };
        const close = { keys: ["Esc"], label: _t("Close") };
        const pressed = { enter: ["↵"], shift: ["⇧"], "shift+enter": ["⇧", "↵"] }[createKey.press];
        const gap = /^\p{L}/u.test(createKey.text) ? " " : "";
        const create = {
            keys: pressed ? ["so", ...pressed] : [`so${gap}${createKey.text}`], label: _t("Create"),
        };
        return {
            create: [{ keys: ["↵"], label: _t("Create") }, close],
            menus: [open, newTab, move, close],
            document: [open, newTab, { keys: ["Tab"], label: _t("Follow the transaction") }, move, close],
        }[this.footer.mode] || [open, newTab, create, move, menus, close];
    }
}

/** The magnifier in the top bar, for people without a keyboard. */
export class GlobalSearchSystrayItem extends Component {
    static template = "prisma_global_search.GlobalSearchSystrayItem";
    iconName = iconName;
    props = useProps();

    setup() {
        this.command = useService("command");
    }

    onClick(ev) {
        if (ev) {
            ev.preventDefault();
            ev.stopPropagation();
        }
        this.command.openMainPalette();
    }
}
