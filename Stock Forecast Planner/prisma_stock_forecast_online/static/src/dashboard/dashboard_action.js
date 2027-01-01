import { _t } from "@web/core/l10n/translation";
import { registry } from "@web/core/registry";
import { user } from "@web/core/user";
import { useService } from "@web/core/utils/hooks";
import { formatDate } from "@web/core/l10n/dates";
import { formatFloat, formatMonetary } from "@web/views/fields/formatters";
import { ControlPanel } from "@web/search/control_panel/control_panel";
import { Dropdown } from "@web/core/dropdown/dropdown";
import { DropdownItem } from "@web/core/dropdown/dropdown_item";
import { standardActionServiceProps } from "@web/webclient/actions/action_plugin";
import { Component, onWillStart, proxy, useProps } from "@odoo/owl";

import { loadSettings } from "../core/forecast_data";
import { DemandHistoryChart, ShortageChart, StockValueChart } from "./dashboard_charts";
import { MAX_PRODUCTS, STATUS, computeDashboard, loadDashboardData, loadPlanningSettings } from "./dashboard_data";

const PAGE = 40;
const HISTORY = [30, 90, 180, 365];

/** Filters a click on the dashboard can put on the product table. */
const FOCUS = {
    instock: { label: _t("In stock"), test: (r) => r.onHand > 0 },
    out: { label: _t("Out of stock"), test: (r) => r.status === "out" },
    critical: { label: _t("Critical"), test: (r) => r.status === "critical" },
    reorder: { label: _t("Below reorder point"), test: (r) => r.status === "reorder" },
    soon: { label: _t("Running out soon"), test: (r) => r.status === "soon" },
    risk: { label: _t("At risk"), test: (r) => ["out", "critical", "reorder", "soon"].includes(r.status) },
    toorder: { label: _t("To order"), test: (r) => r.suggested > 0 },
    late: { label: _t("Waiting for late receipts"), test: (r) => r.late },
    overstock: { label: _t("Overstock"), test: (r) => r.excess > 0 && r.status !== "dead" },
    dead: { label: _t("Dead stock"), test: (r) => r.status === "dead" },
    nodemand: { label: _t("No demand"), test: (r) => r.status === "nodemand" },
    ok: { label: _t("Covered"), test: (r) => r.status === "ok" },
    norule: { label: _t("No reordering rule"), test: (r) => !r.hasRule && r.daily > 0 },
    slow: { label: _t("Slow movers"), test: (r) => r.onHand > 0 && r.daily > 0 && r.cover !== null && r.cover > 90 },
};

const COLUMNS = [
    { key: "name", label: _t("Product"), sort: (r) => r.name.toLowerCase(), align: "start" },
    { key: "class", label: _t("Class"), sort: (r) => r.abc + r.xyz, align: "center", help: _t("ABC by consumption value, XYZ by steadiness of demand") },
    { key: "onHand", label: _t("On hand"), sort: (r) => r.onHand },
    { key: "free", label: _t("Free"), sort: (r) => r.free, optional: true },
    { key: "incoming", label: _t("Incoming"), sort: (r) => r.incoming },
    { key: "outgoing", label: _t("Outgoing"), sort: (r) => r.outgoing },
    { key: "forecast", label: _t("Forecast"), sort: (r) => r.forecast },
    { key: "daily", label: _t("Per day"), sort: (r) => r.daily },
    { key: "cover", label: _t("Days of stock"), sort: (r) => (r.cover === null ? 1e9 : r.cover) },
    { key: "stockout", label: _t("Runs out"), sort: (r) => (r.stockout ? r.stockout.toMillis() : 1e15) },
    { key: "safety", label: _t("Safety stock"), sort: (r) => r.safety, optional: true },
    { key: "reorderPoint", label: _t("Reorder point"), sort: (r) => r.reorderPoint },
    { key: "eoq", label: _t("Order qty"), sort: (r) => r.eoq, optional: true, help: _t("Economic order quantity") },
    { key: "suggested", label: _t("To order"), sort: (r) => r.suggested },
    { key: "value", label: _t("Stock value"), sort: (r) => r.value },
    { key: "status", label: _t("Status"), sort: (r) => STATUS[r.status].order, align: "start" },
];

export class PrismaStockDashboard extends Component {
    static template = "prisma_stock_forecast.StockDashboard";
    static components = { ControlPanel, Dropdown, DropdownItem, StockValueChart, ShortageChart, DemandHistoryChart };

    props = useProps(standardActionServiceProps);

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.notification = useService("notification");
        this.STATUS = STATUS;
        this.HISTORY = HISTORY;
        this.COLUMNS = COLUMNS;
        this.FOCUS = FOCUS;
        const ctx = this.props.action.context || {};
        this.state = proxy({
            loading: true,
            warehouses: [],
            warehouseIds: Array.isArray(ctx.prisma_dash_warehouses) ? ctx.prisma_dash_warehouses : [],
            categories: [],
            categoryId: ctx.prisma_dash_category || 0,
            historyDays: ctx.prisma_dash_history || 90,
            includeDraft: true,
            settings: null,
            planning: null,
            dash: null,
            focus: ctx.prisma_dash_focus || "",
            weekFocus: null,
            classFocus: "",
            categoryFocus: 0,
            search: "",
            sortKey: "stockout",
            sortAsc: true,
            page: 0,
            showOptional: false,
            busy: false,
        });
        onWillStart(() => this.start());
    }

    async start() {
        const companyId = user.activeCompany.id;
        const [isManager, isAdmin] = await Promise.all([
            user.hasGroup("stock.group_stock_manager"),
            user.hasGroup("base.group_system"),
        ]);
        this.isManager = isManager;
        this.isAdmin = isAdmin;
        const [settings, planning, warehouses, categories] = await Promise.all([
            loadSettings(this.orm, companyId),
            loadPlanningSettings(this.orm, companyId),
            this.orm.searchRead("stock.warehouse", [["company_id", "in", user.activeCompanies.map((c) => c.id)]],
                ["id", "name", "code", "view_location_id", "lot_stock_id"]),
            this.orm.searchRead("product.category", [], ["id", "complete_name", "parent_id"], { order: "complete_name" }),
        ]);
        this.state.settings = settings;
        this.state.planning = { ...planning, overstockDays: settings.overstockDays };
        this.state.includeDraft = settings.includeDraft;
        this.state.historyDays = this.props.action.context?.prisma_dash_history || settings.historyDays || 90;
        this.state.warehouses = warehouses;
        const known = new Set(warehouses.map((w) => w.id));
        this.state.warehouseIds = this.state.warehouseIds.filter((id) => known.has(id));
        this.state.categories = categories;
        await this.load();
    }

    /** Selected warehouses, or an empty list for all of them. */
    get selectedWarehouses() {
        return this.state.warehouses.filter((w) => this.state.warehouseIds.includes(w.id));
    }

    get warehouse() {
        return this.selectedWarehouses[0] || null;
    }

    async load() {
        this.state.loading = true;
        try {
            const data = await loadDashboardData(this.orm, {
                warehouses: this.selectedWarehouses,
                categoryId: this.state.categoryId,
                historyDays: this.state.historyDays,
                includeDraft: this.state.includeDraft,
                context: user.context,
            });
            this.state.dash = computeDashboard(data, {
                historyDays: this.state.historyDays,
                settings: this.state.planning,
            });
            this.state.truncated = data.products.length >= MAX_PRODUCTS;
            this.state.page = 0;
        } finally {
            this.state.loading = false;
        }
    }

    // ------------------------------------------------------------------
    // formatting
    // ------------------------------------------------------------------

    qty(value, digits = null) {
        if (value === null || value === undefined) {
            return "";
        }
        const d = digits ?? (Math.abs(value) >= 100 || Number.isInteger(value) ? 0 : 1);
        return formatFloat(value, { digits: [16, d] });
    }

    money(value) {
        return formatMonetary(value || 0, { currencyId: this.state.settings?.currencyId, digits: [16, 0] });
    }

    moneyShort = (value) => {
        const abs = Math.abs(value || 0);
        if (abs >= 1e6) {
            return `${formatFloat(value / 1e6, { digits: [16, 1] })}M`;
        }
        if (abs >= 1e4) {
            return `${formatFloat(value / 1e3, { digits: [16, 0] })}k`;
        }
        return formatFloat(value || 0, { digits: [16, 0] });
    };

    day(date) {
        return date ? formatDate(date) : "";
    }

    daysFromNow(date) {
        if (!date) {
            return "";
        }
        const days = Math.round(date.diff(this.state.dash.today, "days").days);
        if (days === 0) {
            return _t("today");
        }
        if (days === -1) {
            return _t("1 day late");
        }
        if (days === 1) {
            return _t("tomorrow");
        }
        return days < 0 ? _t("%s days late", -days) : _t("in %s days", days);
    }

    // ------------------------------------------------------------------
    // figures for the template
    // ------------------------------------------------------------------

    get kpis() {
        const d = this.state.dash;
        const pct = (n) => (d.rows.length ? Math.round((n / d.rows.length) * 100) : 0);
        return [
            { key: "instock", label: _t("Stock value"), value: this.money(d.stockValue),
                note: d.productsInStock === 1 ? _t("1 product in stock") : _t("%s products in stock", d.productsInStock) },
            { key: "out", label: _t("Out of stock"), value: d.out, tone: d.out ? "danger" : "",
                note: _t("%s%% of products", pct(d.out)) },
            { key: "critical", label: _t("Critical"), value: d.critical, tone: d.critical ? "danger" : "",
                note: _t("Short before a new order arrives") },
            { key: "reorder", label: _t("Below reorder point"), value: d.reorder, tone: d.reorder ? "warning" : "",
                note: _t("Order now to stay covered") },
            { key: "soon", label: _t("Running out soon"), value: d.soon, tone: d.soon ? "warning" : "",
                note: _t("Less than lead time plus a week") },
            { key: "toorder", label: _t("To order"), value: this.money(d.toOrderValue),
                note: d.toOrderCount === 1 ? _t("1 product") : _t("%s products", d.toOrderCount) },
            { key: "late", label: _t("Late receipts"), value: d.lateReceipts.length, tone: d.lateReceipts.length ? "warning" : "",
                note: _t("%s late deliveries", d.lateDeliveries.length) },
            { key: "overstock", label: _t("Overstock"), value: this.money(d.overstockValue),
                note: d.overstockCount === 1 ? _t("1 product above need") : _t("%s products above need", d.overstockCount) },
            { key: "dead", label: _t("Dead stock"), value: this.money(d.deadValue), tone: d.deadCount ? "muted" : "",
                note: _t("%s products not sold in %s days", d.deadCount, this.state.planning.deadDays) },
            { key: "slow", label: _t("Turnover per year"), value: this.qty(d.turnover, 1),
                note: d.daysOfInventory ? _t("%s days of inventory", this.qty(d.daysOfInventory, 0)) : _t("No sales in period") },
            { key: "norule", label: _t("Without reordering rule"), value: d.noRule.length,
                note: _t("Products with demand") },
            { key: "risk", label: _t("Service level target"), value: `${this.qty(this.state.planning.serviceLevel, 0)}%`,
                note: _t("Safety factor %s", this.qty(d.z, 2)) },
        ];
    }

    get statusList() {
        const d = this.state.dash;
        const total = d.rows.length || 1;
        return Object.entries(STATUS).map(([key, info]) => ({
            key, ...info, count: d.byStatus[key].count, value: d.byStatus[key].value,
            pct: (d.byStatus[key].count / total) * 100,
        })).filter((s) => s.count);
    }

    get runningOut() {
        return this.state.dash.rows
            .filter((r) => r.stockout && (r.daily > 0 || r.outgoing > 0) && ["out", "critical", "reorder", "soon"].includes(r.status))
            .sort((a, b) => a.stockout - b.stockout)
            .slice(0, 10);
    }

    get topMovers() {
        return [...this.state.dash.rows].filter((r) => r.consumption > 0)
            .sort((a, b) => b.consumption - a.consumption).slice(0, 10);
    }

    get suggestions() {
        return this.state.dash.noRule.sort((a, b) => b.consumption - a.consumption).slice(0, 10);
    }

    get categoryRows() {
        return this.state.dash.categories.slice(0, 12);
    }

    get filteredRows() {
        let rows = this.state.dash.rows;
        if (this.state.focus && FOCUS[this.state.focus]) {
            rows = rows.filter(FOCUS[this.state.focus].test);
        }
        if (this.state.weekFocus) {
            const ids = new Set(this.state.weekFocus.products);
            rows = rows.filter((r) => ids.has(r.id));
        }
        if (this.state.classFocus) {
            const [a, x] = this.state.classFocus.split("");
            rows = rows.filter((r) => (!a || a === "-" || r.abc === a) && (!x || x === "-" || r.xyz === x));
        }
        if (this.state.categoryFocus) {
            rows = rows.filter((r) => r.category && r.category[0] === this.state.categoryFocus);
        }
        const term = this.state.search.trim().toLowerCase();
        if (term) {
            rows = rows.filter((r) => r.name.toLowerCase().includes(term) || r.code.toLowerCase().includes(term));
        }
        const column = COLUMNS.find((c) => c.key === this.state.sortKey) || COLUMNS[0];
        const dir = this.state.sortAsc ? 1 : -1;
        return [...rows].sort((a, b) => {
            const x = column.sort(a);
            const y = column.sort(b);
            return x < y ? -dir : x > y ? dir : 0;
        });
    }

    get pageRows() {
        const start = this.state.page * PAGE;
        return this.filteredRows.slice(start, start + PAGE);
    }

    get pageInfo() {
        const total = this.filteredRows.length;
        const start = total ? this.state.page * PAGE + 1 : 0;
        return { start, end: Math.min((this.state.page + 1) * PAGE, total), total,
            hasPrev: this.state.page > 0, hasNext: (this.state.page + 1) * PAGE < total };
    }

    get visibleColumns() {
        return COLUMNS.filter((c) => !c.optional || this.state.showOptional);
    }

    get activeFilters() {
        const list = [];
        if (this.state.focus) {
            list.push({ key: "focus", label: FOCUS[this.state.focus].label });
        }
        if (this.state.weekFocus) {
            list.push({ key: "week", label: _t("Going short in week of %s", this.day(this.state.weekFocus.start)) });
        }
        if (this.state.classFocus) {
            list.push({ key: "class", label: _t("Class %s", this.state.classFocus.replace(/-/g, "")) });
        }
        if (this.state.categoryFocus) {
            const c = this.state.dash.categories.find((x) => x.id === this.state.categoryFocus);
            list.push({ key: "category", label: c ? c.name : "" });
        }
        return list;
    }

    get warehouseLabel() {
        const chosen = this.selectedWarehouses;
        if (!chosen.length || chosen.length === this.state.warehouses.length) {
            return _t("All warehouses");
        }
        if (chosen.length > 2) {
            return _t("%s warehouses", chosen.length);
        }
        return chosen.map((w) => w.name).join(", ");
    }

    isWarehouseSelected(id) {
        return !this.state.warehouseIds.length || this.state.warehouseIds.includes(id);
    }

    get categoryLabel() {
        const c = this.state.categories.find((x) => x.id === this.state.categoryId);
        return c ? c.complete_name : _t("All categories");
    }

    get categoryItems() {
        return [{ id: 0, label: _t("All categories"), onSelected: () => this.setCategory(0) },
            ...this.state.categories.map((c) => ({ id: c.id, label: c.complete_name, onSelected: () => this.setCategory(c.id) }))];
    }

    get historyItems() {
        return HISTORY.map((h) => ({ id: h, label: _t("Last %s days", h), onSelected: () => this.setHistory(h) }));
    }

    cell(row, key) {
        switch (key) {
            case "cover":
                return row.cover === null ? "" : this.qty(row.cover, 0);
            case "stockout":
                return row.stockout ? this.day(row.stockout) : "";
            case "value":
                return this.money(row.value);
            case "status":
                return STATUS[row.status].label;
            case "class":
                return row.abc + row.xyz;
            case "daily":
                return this.qty(row.daily, 2);
            case "suggested":
                return row.suggested ? this.qty(row.suggested, 0) : "";
            default:
                return this.qty(row[key]);
        }
    }

    cellClass(row, key) {
        const classes = [];
        if (key === "forecast" && row.forecast < 0) {
            classes.push("text-danger");
        }
        if (key === "stockout" && row.stockout && ["out", "critical"].includes(row.status)) {
            classes.push("text-danger");
        }
        if (key === "suggested" && row.suggested) {
            classes.push("fw-bold");
        }
        return classes.join(" ");
    }

    // ------------------------------------------------------------------
    // actions
    // ------------------------------------------------------------------

    rememberContext() {
        Object.assign(this.props.action.context || {}, {
            prisma_dash_warehouses: [...this.state.warehouseIds],
            prisma_dash_category: this.state.categoryId,
            prisma_dash_history: this.state.historyDays,
            prisma_dash_focus: this.state.focus,
        });
    }

    async setWarehouses(ids) {
        this.state.warehouseIds = ids.length === this.state.warehouses.length ? [] : ids;
        this.state.page = 0;
        this.rememberContext();
        await this.load();
    }

    async toggleWarehouse(id) {
        const current = this.state.warehouseIds.length
            ? this.state.warehouseIds : this.state.warehouses.map((w) => w.id);
        const ids = current.includes(id) ? current.filter((x) => x !== id) : [...current, id];
        if (!ids.length) {
            return;
        }
        await this.setWarehouses(ids);
    }

    async setCategory(id) {
        this.state.categoryId = id;
        this.state.categoryFocus = 0;
        this.rememberContext();
        await this.load();
    }

    async setHistory(days) {
        this.state.historyDays = days;
        this.rememberContext();
        await this.load();
    }

    async toggleDraft() {
        this.state.includeDraft = !this.state.includeDraft;
        await this.load();
    }

    scrollToTable() {
        const el = document.querySelector(".o_pfd_products");
        if (el) {
            el.scrollIntoView({ behavior: "smooth", block: "start" });
        }
    }

    setFocus(key) {
        this.state.focus = this.state.focus === key ? "" : key;
        this.state.page = 0;
        this.rememberContext();
        this.scrollToTable();
    }

    selectWeek = (week) => {
        this.state.weekFocus = this.state.weekFocus?.key === week.key || !week.shortages ? null : week;
        this.state.page = 0;
        if (this.state.weekFocus) {
            this.scrollToTable();
        }
    };

    selectStockWeek = (week) => {
        // products receiving or shipping that week
        const end = week.start.plus({ weeks: 1 });
        const ids = this.state.dash.rows.filter((r) => r.stockout && r.stockout >= week.start && r.stockout < end).map((r) => r.id);
        this.state.weekFocus = { ...week, products: ids };
        this.state.page = 0;
        this.scrollToTable();
    };

    setClass(key) {
        this.state.classFocus = this.state.classFocus === key ? "" : key;
        this.state.page = 0;
        this.scrollToTable();
    }

    setCategoryFocus(id) {
        this.state.categoryFocus = this.state.categoryFocus === id ? 0 : id;
        this.state.page = 0;
        this.scrollToTable();
    }

    clearFilter(key) {
        if (key === "focus") {
            this.state.focus = "";
        } else if (key === "week") {
            this.state.weekFocus = null;
        } else if (key === "class") {
            this.state.classFocus = "";
        } else if (key === "category") {
            this.state.categoryFocus = 0;
        }
        this.state.page = 0;
    }

    clearAll() {
        this.state.focus = "";
        this.state.weekFocus = null;
        this.state.classFocus = "";
        this.state.categoryFocus = 0;
        this.state.search = "";
        this.state.page = 0;
    }

    sortBy(key) {
        if (this.state.sortKey === key) {
            this.state.sortAsc = !this.state.sortAsc;
        } else {
            this.state.sortKey = key;
            this.state.sortAsc = !["value", "suggested", "daily", "outgoing", "incoming", "onHand"].includes(key);
        }
        this.state.page = 0;
    }

    onSearch(ev) {
        this.state.search = ev.target.value;
        this.state.page = 0;
    }

    prevPage() {
        if (this.state.page > 0) {
            this.state.page--;
        }
    }

    nextPage() {
        if (this.pageInfo.hasNext) {
            this.state.page++;
        }
    }

    toggleOptional() {
        this.state.showOptional = !this.state.showOptional;
    }

    openForecast(row) {
        return this.action.doAction({
            type: "ir.actions.client",
            tag: "stock_forecasted",
            name: _t("Forecasted Report"),
            context: {
                active_model: "product.product",
                active_id: row.id,
                warehouse_id: this.state.warehouseIds[0] || undefined,
                prisma_warehouse_ids: this.state.warehouseIds.length ? [...this.state.warehouseIds] : this.state.warehouses.map((w) => w.id),
            },
        });
    }

    openProducts() {
        const ids = this.filteredRows.map((r) => r.id);
        return this.action.doAction({
            type: "ir.actions.act_window",
            name: _t("Products"),
            res_model: "product.product",
            views: [[false, "list"], [false, "form"]],
            domain: [["id", "in", ids]],
        });
    }

    openPicking(entry) {
        if (entry.picking) {
            return this.action.doAction({
                type: "ir.actions.act_window", res_model: "stock.picking", res_id: entry.picking[0],
                views: [[false, "form"]],
            });
        }
    }

    openLateReceipts() {
        const ids = this.state.dash.lateReceipts.filter((e) => e.picking).map((e) => e.picking[0]);
        return this.action.doAction({
            type: "ir.actions.act_window", name: _t("Late receipts"), res_model: "stock.picking",
            views: [[false, "list"], [false, "form"]], domain: [["id", "in", ids]],
        });
    }

    openRules() {
        return this.action.doAction("stock.action_orderpoint");
    }

    openReplenishment() {
        return this.action.doAction("stock.action_replenishment");
    }

    openSettings() {
        return this.action.doAction("stock.action_stock_config_settings");
    }

    defaultWarehouse() {
        return this.warehouse || this.state.warehouses[0];
    }

    ruleValues(row) {
        const wh = this.defaultWarehouse();
        return {
            product_id: row.id,
            warehouse_id: wh.id,
            location_id: wh.lot_stock_id[0],
            product_min_qty: Math.ceil(row.reorderPoint),
            product_max_qty: Math.ceil(row.reorderPoint + row.eoq),
            trigger: "manual",
        };
    }

    async createRule(row) {
        await this.orm.create("stock.warehouse.orderpoint", [this.ruleValues(row)]);
        this.notification.add(_t("Reordering rule created for %s", row.name), { type: "success" });
        await this.load();
    }

    async createAllRules() {
        const rows = this.state.dash.noRule;
        if (!rows.length) {
            return;
        }
        this.state.busy = true;
        try {
            await this.orm.create("stock.warehouse.orderpoint", rows.map((r) => this.ruleValues(r)));
            this.notification.add(_t("%s reordering rules created", rows.length), { type: "success" });
            await this.load();
        } finally {
            this.state.busy = false;
        }
    }

    replenish(row) {
        return this.action.doAction({
            res_model: "product.replenish", name: _t("Product Replenish"), type: "ir.actions.act_window",
            views: [[false, "form"]], target: "new",
            context: { ...user.context, default_product_id: row.id, default_quantity: row.suggested || 1,
                default_warehouse_id: this.defaultWarehouse()?.id },
        }, { onClose: () => this.load() });
    }

    exportCsv() {
        const head = ["Reference", "Product", "Category", "ABC", "XYZ", "On hand", "Free", "Incoming", "Outgoing",
            "Forecast", "Per day", "Days of stock", "Runs out", "Lead time", "Safety stock", "Reorder point",
            "Order qty", "To order", "Unit cost", "Stock value", "Status"];
        const esc = (v) => `"${String(v ?? "").replace(/"/g, '""')}"`;
        const round = (v, d = 2) => (v === null || v === undefined ? "" : Math.round(v * 10 ** d) / 10 ** d);
        const lines = [head.map(esc).join(",")];
        for (const r of this.filteredRows) {
            lines.push([r.code, r.name, r.category ? r.category[1] : "", r.abc, r.xyz, round(r.onHand), round(r.free),
                round(r.incoming), round(r.outgoing), round(r.forecast), round(r.daily, 3), round(r.cover, 1),
                r.stockout ? r.stockout.toISODate() : "", r.lead, round(r.safety), round(r.reorderPoint), round(r.eoq),
                round(r.suggested), round(r.cost), round(r.value), STATUS[r.status].label].map(esc).join(","));
        }
        const blob = new Blob(["\ufeff" + lines.join("\n")], { type: "text/csv;charset=utf-8" });
        const url = URL.createObjectURL(blob);
        const link = document.createElement("a");
        link.href = url;
        link.download = `stock_forecast_${this.state.dash.today.toISODate()}.csv`;
        document.body.appendChild(link);
        link.click();
        link.remove();
        URL.revokeObjectURL(url);
    }
}

registry.category("actions").add("prisma_stock_forecast_dashboard", PrismaStockDashboard);
