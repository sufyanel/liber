import { _t } from "@web/core/l10n/translation";
import { registry } from "@web/core/registry";
import { loadBundle } from "@web/core/assets";
import { user } from "@web/core/user";
import { useService } from "@web/core/utils/hooks";
import { formatDate, formatDateTime } from "@web/core/l10n/dates";
import { formatFloat, formatMonetary } from "@web/views/fields/formatters";
import { Dropdown } from "@web/core/dropdown/dropdown";
import { DropdownItem } from "@web/core/dropdown/dropdown_item";
import { standardActionServiceProps } from "@web/webclient/actions/action_plugin";
import { Component, onWillDestroy, onWillStart, proxy, t, useProps } from "@odoo/owl";

import { edition, lf } from "../core/edition";
import { loadSettings } from "../core/forecast_data";
import { BLUE, BLUE_FILL, GREEN, PfdChart, RED } from "./dashboard_charts";
import { STATUS, loadDashboard, selectedWarehouses } from "./dashboard_data";

const { DateTime } = luxon;

// figures older than this are refreshed in the background when the screen opens
const STALE_MINUTES = 60;

export class PfdScorecard extends Component {
    static template = "prisma_stock_forecast.Scorecard";
    props = useProps({
        title: t.string(),
        value: t.any(),
        base: t.any().optional(""),
        tone: t.string().optional(""),
        click: t.function().optional(),
    });
}

export class PfdLineTable extends Component {
    static template = "prisma_stock_forecast.LineTable";
    props = useProps({
        rows: t.array(),
        barField: t.string(),
        fa: t.function(),
        fb: t.function(),
        colA: t.string(),
        colB: t.string(),
        empty: t.string(),
        bar: t.function(),
        open: t.function(),
    });
}

export class PrismaStockDashboard extends Component {
    static template = "prisma_stock_forecast.StockDashboard";
    static components = { Dropdown, DropdownItem, PfdChart, Scorecard: PfdScorecard, LineTable: PfdLineTable };

    props = useProps(standardActionServiceProps);

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.notification = useService("notification");
        this.STATUS = STATUS;
        const ctx = this.props.action.context || {};
        this.state = proxy({
            loading: true,
            refreshing: false,
            warehouses: [],
            categories: [],
            filters: {
                warehouseIds: Array.isArray(ctx.prisma_dash_warehouses) ? ctx.prisma_dash_warehouses : [],
                categoryId: ctx.prisma_dash_category || 0,
                vendorId: 0,
                abc: "",
            },
            vendorName: "",
            settings: null,
            dash: null,
        });
        onWillStart(() => this.start());
        onWillDestroy(() => (this.isDestroyed = true));
    }

    get companyIds() {
        return user.activeCompanies.map((c) => c.id);
    }

    async start() {
        const [isManager, settings, warehouses, categories] = await Promise.all([
            loadBundle("web.chartjs_lib").then(() => user.hasGroup("stock.group_stock_manager")),
            loadSettings(this.orm, user.activeCompany.id),
            this.orm.searchRead("stock.warehouse", [["company_id", "in", this.companyIds]],
                ["id", "name", "code", "view_location_id", "company_id"]),
            this.orm.searchRead("product.category", [], ["id", "complete_name"], { order: "complete_name" }),
        ]);
        this.isManager = isManager;
        this.state.settings = settings;
        this.state.warehouses = warehouses;
        this.state.categories = categories;
        const known = new Set(warehouses.map((w) => w.id));
        this.state.filters.warehouseIds = this.state.filters.warehouseIds.filter((id) => known.has(id));
        await this.load();
        const dash = this.state.dash;
        if (!dash.hasSnapshot) {
            // first visit: build the figures now
            await this.refresh();
        } else if (settings.refreshOnOpen && dash.refreshedOn &&
            DateTime.now().diff(dash.refreshedOn, "minutes").minutes > STALE_MINUTES) {
            this.refresh();
        }
    }

    async load() {
        this.state.loading = true;
        try {
            this.state.dash = await loadDashboard(this.orm, {
                filters: this.state.filters,
                warehouses: this.state.warehouses,
                companyIds: this.companyIds,
                historyDays: this.state.settings.historyDays,
            });
        } finally {
            this.state.loading = false;
        }
    }

    async refresh() {
        if (this.state.refreshing) {
            return;
        }
        this.state.refreshing = true;
        const before = this.state.dash?.refreshedOn?.toMillis() || 0;
        try {
            const result = await edition.refreshPlanning(this.orm, this.companyIds);
            if (result && result.queued) {
                // rebuilt by the scheduled action: check for new figures now and then
                this.notification.add(_t("The figures are being rebuilt in the background. " +
                    "The dashboard updates by itself when they are ready."), { type: "info" });
                for (let i = 0; i < 40; i++) {
                    await new Promise((resolve) => setTimeout(resolve, 15000));
                    if (this.isDestroyed) {
                        return;
                    }
                    await this.load();
                    if ((this.state.dash?.refreshedOn?.toMillis() || 0) > before) {
                        break;
                    }
                }
            } else {
                await this.load();
            }
        } finally {
            this.state.refreshing = false;
        }
    }

    // ------------------------------------------------------------------
    // filters
    // ------------------------------------------------------------------

    get warehouseLabel() {
        const ids = this.state.filters.warehouseIds;
        if (!ids.length || ids.length === this.state.warehouses.length) {
            return _t("All warehouses");
        }
        const chosen = this.state.warehouses.filter((w) => ids.includes(w.id));
        return chosen.length > 2 ? _t("%s warehouses", chosen.length) : chosen.map((w) => w.name).join(", ");
    }

    get categoryLabel() {
        const cat = this.state.categories.find((c) => c.id === this.state.filters.categoryId);
        return cat ? cat.complete_name : _t("All categories");
    }

    isWarehouseOn(id) {
        return this.state.filters.warehouseIds.includes(id);
    }

    toggleWarehouse(id) {
        const ids = this.state.filters.warehouseIds;
        this.state.filters.warehouseIds = ids.includes(id) ? ids.filter((i) => i !== id) : [...ids, id];
        this.load();
    }

    onlyWarehouse(id) {
        this.state.filters.warehouseIds = [id];
        this.load();
    }

    allWarehouses() {
        this.state.filters.warehouseIds = [];
        this.load();
    }

    setCategory(id) {
        this.state.filters.categoryId = id;
        this.load();
    }

    setAbc(value) {
        this.state.filters.abc = this.state.filters.abc === value ? "" : value;
        this.load();
    }

    setVendor(id, name) {
        this.state.filters.vendorId = id;
        this.state.vendorName = name || "";
        this.load();
    }

    get hasFilters() {
        const f = this.state.filters;
        return f.warehouseIds.length || f.categoryId || f.vendorId || f.abc;
    }

    clearFilters() {
        Object.assign(this.state.filters, { warehouseIds: [], categoryId: 0, vendorId: 0, abc: "" });
        this.load();
    }

    // ------------------------------------------------------------------
    // formatting
    // ------------------------------------------------------------------

    qty(value) {
        if (value === null || value === undefined || value === false) {
            return "";
        }
        const digits = Math.abs(value) >= 100 || Number.isInteger(value) ? 0 : 1;
        return formatFloat(value, { digits: [16, digits] });
    }

    count(value) {
        return formatFloat(value || 0, { digits: [16, 0] });
    }

    money(value) {
        if (!this.state.settings.showValue) {
            return "";
        }
        return formatMonetary(value || 0, { currencyId: this.state.settings.currencyId, digits: [16, 0] });
    }

    /** Money for the score cards: large amounts in thousands or millions, as Odoo's dashboards do. */
    bigMoney(value) {
        if (!this.state.settings.showValue) {
            return "";
        }
        const abs = Math.abs(value || 0);
        const currencyId = this.state.settings.currencyId;
        if (abs >= 1e7) {
            return formatMonetary(value / 1e6, { currencyId, digits: [16, 1] }) + "M";
        }
        if (abs >= 1e5) {
            return formatMonetary(value / 1e3, { currencyId, digits: [16, 0] }) + "k";
        }
        return formatMonetary(value || 0, { currencyId, digits: [16, 0] });
    }

    short = (value) => {
        const abs = Math.abs(value || 0);
        if (abs >= 1e6) {
            return `${formatFloat(value / 1e6, { digits: [16, 1] })}M`;
        }
        if (abs >= 1e4) {
            return `${formatFloat(value / 1e3, { digits: [16, 0] })}k`;
        }
        return formatFloat(value || 0, { digits: [16, 0] });
    };

    moneyShort = (value) => (this.state.settings.showValue ? this.short(value) : "");

    percent(part, whole) {
        return whole ? `${formatFloat((part / whole) * 100, { digits: [16, 0] })}%` : "0%";
    }

    day(value) {
        if (!value) {
            return "";
        }
        const d = typeof value === "string" ? DateTime.fromISO(value) : value;
        return formatDate(d);
    }

    when(value) {
        if (!value) {
            return "";
        }
        const d = typeof value === "string" ? DateTime.fromISO(value) : value;
        const days = Math.round(d.diff(this.state.dash.today, "days").days);
        if (days === 0) {
            return _t("today");
        }
        if (days < 0) {
            return _t("%s days ago", -days);
        }
        return days === 1 ? _t("tomorrow") : _t("in %s days", days);
    }

    lateBy(value) {
        const d = DateTime.fromSQL(value, { zone: "utc" }).setZone("default").startOf("day");
        const days = Math.round(this.state.dash.today.diff(d, "days").days);
        return days <= 0 ? _t("due today") : _t("%s days late", days);
    }

    cover(value) {
        if (value >= 9999) {
            return "\u221E";
        }
        return formatFloat(value, { digits: [16, value < 10 ? 1 : 0] });
    }

    get refreshedText() {
        const stamp = this.state.dash?.refreshedOn;
        return stamp ? _t("Figures of %s", formatDateTime(stamp, { showSeconds: false })) : _t("No figures yet");
    }

    barFn = (value, rows, field) => this.bar(value, rows, field);
    openProductFn = (line) => this.openProduct(line);

    bar(value, rows, field) {
        const max = Math.max(...rows.map((r) => Math.abs(r[field] || 0)), 0);
        const width = max ? Math.round((Math.abs(value || 0) / max) * 100) : 0;
        return `background: linear-gradient(to right, var(--pfd-bar) ${width}%, transparent ${width}%);`;
    }

    cellStyle(key) {
        const cell = this.state.dash.cells[key];
        const max = Math.max(...Object.values(this.state.dash.cells).map((c) => c.value), 0);
        const alpha = cell && max ? 0.08 + (cell.value / max) * 0.5 : 0;
        return `background-color: rgba(78, 167, 242, ${alpha.toFixed(2)});`;
    }

    // ------------------------------------------------------------------
    // charts
    // ------------------------------------------------------------------

    get valueChart() {
        const weeks = this.state.dash.weeks;
        return {
            labels: weeks.map((w) => DateTime.fromISO(w.start).toFormat("dd LLL")),
            datasets: [
                {
                    type: "line", label: String(_t("Stock value")), data: weeks.map((w) => w.value),
                    borderColor: BLUE, backgroundColor: BLUE_FILL, fill: true, tension: 0.25,
                    pointRadius: 3, pointBackgroundColor: BLUE, order: 0,
                },
                { type: "bar", label: String(_t("Receipts")), data: weeks.map((w) => w.inValue), backgroundColor: GREEN, order: 1, barPercentage: 0.5, yAxisID: "y1" },
                { type: "bar", label: String(_t("Deliveries")), data: weeks.map((w) => w.outValue), backgroundColor: RED, order: 1, barPercentage: 0.5, yAxisID: "y1" },
            ],
        };
    }

    get statusChart() {
        const rows = this.state.dash.statusRows.filter((r) => r.count);
        return {
            rows,
            labels: rows.map((r) => String(r.label)),
            datasets: [{ label: String(_t("Products")), data: rows.map((r) => r.count), backgroundColor: rows.map((r) => r.color), borderWidth: 1 }],
        };
    }

    get shortageChart() {
        const weeks = this.state.dash.shortageWeeks;
        return {
            labels: weeks.map((w) => w.start.toFormat("dd LLL")),
            datasets: [{ label: String(_t("Products running out")), data: weeks.map((w) => w.count), backgroundColor: RED, borderRadius: 3 }],
        };
    }

    get demandChart() {
        const weeks = this.state.dash.demandWeeks;
        return {
            labels: weeks.map((w) => w.start.toFormat("dd LLL")),
            datasets: [{ label: String(_t("Units delivered")), data: weeks.map((w) => w.qty), backgroundColor: BLUE, borderRadius: 3 }],
        };
    }

    // ------------------------------------------------------------------
    // drill down into standard Odoo screens
    // ------------------------------------------------------------------

    openLines(title, extra = [], context = {}) {
        this.action.doAction({
            type: "ir.actions.act_window",
            name: title,
            res_model: edition.lineModel,
            views: [[false, "list"], [false, "pivot"], [false, "graph"], [false, "form"]],
            domain: [...this.state.dash.domain, ...extra],
            context: { ...context },
        });
    }

    openStatus(key) {
        this.openLines(STATUS[key].label, [[lf("status"), "=", key]]);
    }

    openStatusIndex = (index) => {
        this.openStatus(this.statusChart.rows[index].key);
    };

    openAll() {
        this.openLines(_t("Stock Planning"));
    }

    openInStock() {
        this.openLines(_t("Products in stock"), [[lf("on_hand"), ">", 0]], { [`search_default_group_categ`]: 1 });
    }

    openToOrder() {
        this.openLines(_t("To order"), [[lf("suggested_qty"), ">", 0]]);
    }

    openRunningOut() {
        this.openLines(_t("Running out"), [[lf("stockout_date"), "!=", false], [lf("daily_demand"), ">", 0]]);
    }

    openOverstock() {
        this.openLines(_t("Overstock"), [[lf("excess_value"), ">", 0], [lf("status"), "!=", "dead"]]);
    }

    openNoRule() {
        this.openLines(_t("Without reordering rule"), [[lf("has_rule"), "=", false], [lf("daily_demand"), ">", 0]]);
    }

    openTurnover() {
        this.openLines(_t("Turnover by category"), [[lf("on_hand"), ">", 0]], { search_default_group_categ: 1 });
    }

    openCell(key) {
        this.openLines(_t("Class %s", key), [[lf("abc"), "=", key[0]], [lf("xyz"), "=", key[1]],
            "|", [lf("on_hand"), ">", 0], [lf("demand_qty"), ">", 0]]);
    }

    openCategory(cat) {
        this.openLines(cat.name, [[lf("categ_id"), "=", cat.id]]);
    }

    openVendor(vendor) {
        this.openLines(_t("To order from %s", vendor.name), [[lf("vendor_id"), "=", vendor.id], [lf("suggested_qty"), ">", 0]]);
    }

    openShortageWeek = (index) => {
        const week = this.state.dash.shortageWeeks[index];
        const end = week.start.plus({ weeks: 1 }).toISODate();
        const extra = [[lf("stockout_date"), "<", end]];
        if (index > 0) {
            extra.push([lf("stockout_date"), ">=", week.key]);
        }
        this.openLines(_t("Running out in the week of %s", week.start.toFormat("dd LLL")), extra);
    };

    openValueWeek = (index) => {
        this.openShortageWeek(index);
    };

    openDemandWeek = (index) => {
        const week = this.state.dash.demandWeeks[index];
        const fmt = (d) => d.toUTC().toFormat("yyyy-MM-dd HH:mm:ss");
        const views = selectedWarehouses(this.state.filters, this.state.warehouses).map((w) => w.view_location_id[0]);
        this.action.doAction({
            type: "ir.actions.act_window",
            name: _t("Delivered in the week of %s", week.start.toFormat("dd LLL")),
            res_model: "stock.move",
            views: [[false, "list"], [false, "pivot"], [false, "form"]],
            domain: [["state", "=", "done"], ["date", ">=", fmt(week.start)], ["date", "<", fmt(week.start.plus({ weeks: 1 }))],
                ["location_id", "child_of", views], ["location_dest_id.usage", "in", ["customer", "production"]]],
            context: { search_default_groupby_product_id: 1 },
        });
    };

    openPickings(code, title) {
        const now = DateTime.now().toUTC().toFormat("yyyy-MM-dd HH:mm:ss");
        const ids = selectedWarehouses(this.state.filters, this.state.warehouses).map((w) => w.id);
        this.action.doAction({
            type: "ir.actions.act_window",
            name: title,
            res_model: "stock.picking",
            views: [[false, "list"], [false, "kanban"], [false, "form"]],
            domain: [["picking_type_code", "=", code], ["state", "in", ["waiting", "confirmed", "assigned"]],
                ["scheduled_date", "<", now], ["picking_type_id.warehouse_id", "in", ids]],
        });
    }

    openLateReceipts() {
        this.openPickings("incoming", _t("Late receipts"));
    }

    openLateDeliveries() {
        this.openPickings("outgoing", _t("Late deliveries"));
    }

    openPicking(id) {
        this.action.doAction({
            type: "ir.actions.act_window",
            res_model: "stock.picking",
            res_id: id,
            views: [[false, "form"]],
        });
    }

    openProduct(line) {
        const whs = line.warehouse_id ? [line.warehouse_id[0]]
            : selectedWarehouses(this.state.filters, this.state.warehouses).map((w) => w.id);
        this.action.doAction({
            type: "ir.actions.client",
            tag: "stock_forecasted",
            name: _t("Forecasted Report"),
            context: {
                active_model: "product.product",
                active_id: line.product_id[0],
                prisma_warehouse_ids: whs,
                warehouse_id: whs[0],
            },
        });
    }

    openReplenishment() {
        this.action.doAction("stock.action_replenishment");
    }

    openSettings() {
        this.action.doAction("stock.action_stock_config_settings");
    }

    selectWarehouseRow(row) {
        this.onlyWarehouse(row.id);
    }
}

registry.category("actions").add("prisma_stock_forecast_dashboard", PrismaStockDashboard);
