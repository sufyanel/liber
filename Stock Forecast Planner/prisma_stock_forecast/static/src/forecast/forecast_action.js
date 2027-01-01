import { _t } from "@web/core/l10n/translation";
import { registry } from "@web/core/registry";
import { loadBundle } from "@web/core/assets";
import { user } from "@web/core/user";
import { useService } from "@web/core/utils/hooks";
import { formatDate } from "@web/core/l10n/dates";
import { formatFloat, formatMonetary } from "@web/views/fields/formatters";
import { ControlPanel } from "@web/search/control_panel/control_panel";
import { Dropdown } from "@web/core/dropdown/dropdown";
import { DropdownItem } from "@web/core/dropdown/dropdown_item";
import { standardActionServiceProps } from "@web/webclient/actions/action_plugin";
import { StockForecasted } from "@stock/stock_forecasted/stock_forecasted";
import { ForecastedButtons } from "@stock/stock_forecasted/forecasted_buttons";
import { ForecastedDetails } from "@stock/stock_forecasted/forecasted_details";
import { Component, markup, onWillStart, proxy, t, useProps } from "@odoo/owl";

import { edition, pf } from "../core/edition";
import { ForecastChart, DemandChart } from "../core/charts";
import {
    NO_DEMAND_COVER,
    STATUS_INFO,
    IN_LABELS,
    OUT_LABELS,
    computeForecast,
    loadForecastData,
    loadProductPlanning,
    loadSettings,
} from "../core/forecast_data";

const RANGES = [30, 90, 180, 365];

/** One label and value line of a detail box. */
export class ForecastRow extends Component {
    static template = "prisma_stock_forecast.Row";

    props = useProps({
        label: t.any(),
        value: t.any().optional(""),
        sub: t.any().optional(""),
        tone: t.any().optional(""),
        click: t.any().optional(false),
        name: t.any().optional(""),
    });

    onClick() {
        if (this.props.click) {
            this.props.click();
        }
    }
}
const HISTORY = [30, 90, 180, 365];

export class PrismaForecastAction extends Component {
    static template = "prisma_stock_forecast.ForecastAction";
    static components = {
        ControlPanel,
        Dropdown,
        DropdownItem,
        StockForecasted,
        ForecastedButtons,
        ForecastedDetails,
        ForecastChart,
        DemandChart,
        Row: ForecastRow,
    };

    props = useProps(standardActionServiceProps);

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.notification = useService("notification");
        this.RANGES = RANGES;
        this.HISTORY = HISTORY;
        this.STATUS_INFO = STATUS_INFO;
        this.inLabels = IN_LABELS;
        this.outLabels = OUT_LABELS;
        this.lineFilters = [
            { key: "all", label: _t("All") },
            { key: "in", label: _t("Incoming") },
            { key: "out", label: _t("Outgoing") },
            { key: "late", label: _t("Late") },
            { key: "short", label: _t("Short") },
            { key: "draft", label: _t("Draft") },
        ];

        this.context = proxy(this.props.action.context || {});
        if (!this.context.active_id && this.props.action.params?.active_id) {
            this.context.active_id = this.props.action.params.active_id;
            this.context.active_model = this.props.action.params.active_model;
        }
        this.title = this.props.action.name || _t("Forecasted Report");
        this.state = proxy({
            loading: true,
            classic: false,
            settings: null,
            warehouses: [],
            variants: [],
            variantId: this.context.prisma_variant_id || 0,
            range: 90,
            historyDays: 90,
            includeDraft: true,
            showTrend: true,
            whIds: [],
            tab: "timeline",
            lineFilter: "all",
            data: null,
            forecast: null,
            docs: null,
            uom: "",
            productName: "",
            imageUrl: "",
            error: false,
            loadCount: 0,
        });
        onWillStart(() => this.start());
    }

    // ------------------------------------------------------------------
    // loading
    // ------------------------------------------------------------------

    get resModel() {
        return this.context.active_model || this.props.action.res_model || "product.template";
    }

    get productId() {
        return this.context.active_id;
    }

    async start() {
        // the charts are drawn by child components; Chart.js must be there first
        const [isManager] = await Promise.all([
            user.hasGroup("stock.group_stock_manager"),
            loadBundle("web.chartjs_lib"),
        ]);
        this.isManager = isManager;
        const settings = await loadSettings(this.orm, user.activeCompany.id);
        this.state.settings = settings;
        this.state.classic = Boolean(this.context.prisma_classic) || !settings.newScreen || !this.productId;
        if (this.state.classic) {
            return;
        }
        this.state.range = this.context.prisma_range || settings.range;
        this.state.historyDays = this.context.prisma_history || settings.historyDays;
        this.state.includeDraft = this.context.prisma_draft ?? settings.includeDraft;
        this.planning = await loadProductPlanning(this.orm, user.activeCompany.id);
        this.state.warehouses = await this.orm.searchRead("stock.warehouse",
            [["company_id", "in", user.activeCompanies.map((c) => c.id)]],
            ["id", "name", "code", "view_location_id", "lot_stock_id", "company_id"]);
        if (!this.state.warehouses.length) {
            this.state.classic = true;
            return;
        }
        const known = new Set(this.state.warehouses.map((w) => w.id));
        let wanted = this.context.prisma_warehouse_ids || this.context.warehouse_id || [];
        wanted = (Array.isArray(wanted) ? wanted : [wanted]).filter((id) => known.has(id));
        if (!wanted.length) {
            const own = this.state.warehouses.find((w) => w.company_id[0] === user.activeCompany.id);
            wanted = [(own || this.state.warehouses[0]).id];
        }
        this.state.whIds = wanted;
        this.context.warehouse_id = wanted[0];
        if (this.resModel === "product.template") {
            const [tmpl] = await this.orm.read("product.template", [this.productId],
                ["display_name", "product_variant_ids", "uom_id"]);
            this.state.productName = tmpl.display_name;
            this.state.uom = tmpl.uom_id ? tmpl.uom_id[1] : "";
            this.state.imageUrl = `/web/image/product.template/${tmpl.id}/image_128`;
            this.state.variants = tmpl.product_variant_ids.length > 1
                ? await this.orm.read("product.product", tmpl.product_variant_ids, ["display_name"])
                : [];
            this.templateVariantIds = tmpl.product_variant_ids;
            this.templateId = tmpl.id;
        } else {
            const [product] = await this.orm.read("product.product", [this.productId],
                ["display_name", "uom_id", "product_tmpl_id"]);
            this.templateId = product.product_tmpl_id[0];
            this.state.productName = product.display_name;
            this.state.uom = product.uom_id ? product.uom_id[1] : "";
            this.state.imageUrl = `/web/image/product.product/${product.id}/image_128`;
            this.templateVariantIds = [product.id];
        }
        await this.load();
    }

    get productIds() {
        return this.state.variantId ? [this.state.variantId] : this.templateVariantIds;
    }

    get selectedWarehouses() {
        const chosen = this.state.warehouses.filter((w) => this.state.whIds.includes(w.id));
        return chosen.length ? chosen : [this.state.warehouses[0]];
    }

    /** First selected warehouse: Odoo's own buttons and wizards take one. */
    get warehouse() {
        return this.selectedWarehouses[0];
    }

    get warehouseLabel() {
        const chosen = this.selectedWarehouses;
        if (chosen.length === this.state.warehouses.length && chosen.length > 1) {
            return _t("All warehouses");
        }
        if (chosen.length > 2) {
            return _t("%s warehouses", chosen.length);
        }
        return chosen.map((w) => w.name).join(", ");
    }

    async load() {
        this.state.loading = true;
        const reportModel = this.state.variantId || this.resModel === "product.product"
            ? "stock.forecasted_product_product" : "stock.forecasted_product_template";
        const docIds = this.state.variantId ? [this.state.variantId] : [this.productId];
        try {
            const [data, reports] = await Promise.all([
                loadForecastData(this.orm, {
                    productIds: this.productIds,
                    templateId: this.templateId,
                    selected: this.selectedWarehouses,
                    warehouses: this.state.warehouses,
                    includeDraft: this.state.includeDraft,
                    historyDays: this.state.historyDays,
                    context: user.context,
                }),
                Promise.all(this.selectedWarehouses.map((wh) =>
                    this.orm.call(reportModel, "get_report_values", [], {
                        context: { ...this.context, warehouse_id: wh.id }, docids: docIds,
                    }).then((report) => ({
                        warehouse: wh,
                        docs: {
                            ...report.docs,
                            precision: report.precision,
                            lead_horizon_date: this.context.lead_horizon_date,
                            qty_to_order: this.context.qty_to_order,
                        },
                    }))
                )),
            ]);
            this.state.data = data;
            this.state.reports = reports;
            this.state.docs = reports[0].docs;
            this.state.error = false;
            this.state.loadCount++;
            this.recompute();
        } catch (error) {
            this.state.error = true;
            throw error;
        } finally {
            this.state.loading = false;
        }
    }

    recompute() {
        if (!this.state.data) {
            return;
        }
        // lead time of the routes, used when there is no reordering rule
        const delays = Object.values(this.state.docs?.product || {})
            .map((p) => p.leadtime?.total_delay || 0).filter((d) => d > 0);
        const forecast = computeForecast(this.state.data, {
            rangeDays: this.state.range,
            historyDays: this.state.historyDays,
            settings: this.state.settings,
            planning: this.planning,
            routeLead: delays.length ? Math.min(...delays) : 0,
        });
        if (forecast.rules.length) {
            const ruleValue = forecast.rules.reduce((t, r) => t + (r[pf("order_value")] || 0), 0);
            if (ruleValue) {
                forecast.suggestedValue = ruleValue;
            }
        }
        this.state.forecast = forecast;
    }

    // ------------------------------------------------------------------
    // formatting
    // ------------------------------------------------------------------

    get precision() {
        return this.state.docs?.precision ?? 2;
    }

    formatQty = (value) => {
        if (value === false || value === undefined || value === null) {
            return "";
        }
        const rounded = Math.round(value * 10 ** this.precision) / 10 ** this.precision;
        const digits = Number.isInteger(rounded) ? 0 : this.precision;
        return formatFloat(rounded, { digits: [16, digits] });
    };

    formatMoney(value) {
        return formatMonetary(value || 0, { currencyId: this.state.settings.currencyId });
    }

    formatDay(date) {
        return date ? formatDate(date) : "";
    }

    relative(date) {
        if (!date) {
            return "";
        }
        const days = Math.round(date.diff(this.state.forecast.today, "days").days);
        if (days === 0) {
            return _t("today");
        }
        if (days === -1) {
            return _t("yesterday");
        }
        if (days === 1) {
            return _t("tomorrow");
        }
        if (days < 0) {
            return _t("%s days ago", -days);
        }
        return _t("in %s days", days);
    }

    get coverText() {
        const f = this.state.forecast;
        if (f.cover >= NO_DEMAND_COVER) {
            return "\u221E";
        }
        return formatFloat(f.cover, { digits: [16, f.cover < 10 ? 1 : 0] });
    }

    get coverPercent() {
        const f = this.state.forecast;
        const target = Math.max(f.leadDays + this.state.settings.soonDays, 1) * 2;
        return Math.min(100, Math.round((Math.min(f.cover, NO_DEMAND_COVER) / target) * 100));
    }

    get trendText() {
        const pct = Math.round(this.state.forecast.trend * 100);
        return `${pct > 0 ? "+" : ""}${pct}%`;
    }

    get draftInfo() {
        const products = (this.state.reports || []).flatMap((r) => Object.values(r.docs?.product || {}));
        const totals = {};
        for (const product of products) {
            for (const [key, value] of Object.entries(product)) {
                const pending = value && typeof value === "object" && ("in" in value || "out" in value);
                if (pending && key.endsWith("_qty") && key !== "draft_picking_qty") {
                    totals[key] = totals[key] || { in: 0, out: 0 };
                    totals[key].in += value.in || 0;
                    totals[key].out += value.out || 0;
                }
            }
        }
        const labels = {
            draft_sale_qty: _t("quotations"),
            draft_purchase_qty: _t("requests for quotation"),
            draft_production_qty: _t("draft manufacturing orders"),
            subscription_qty: _t("subscriptions"),
        };
        return Object.entries(totals)
            .filter(([, v]) => v.in || v.out)
            .map(([key, v]) => ({ key, label: labels[key] || key.replace(/_/g, " "), in: v.in, out: v.out }));
    }

    get filteredLines() {
        const f = this.state.forecast;
        const filter = this.state.lineFilter;
        return f.lines.filter((line) => {
            if (filter === "in" || filter === "out") {
                return line.kind === filter;
            }
            if (filter === "late") {
                return line.late;
            }
            if (filter === "draft") {
                return line.draft;
            }
            if (filter.startsWith("src:")) {
                const [, kind, source] = filter.split(":");
                return line.kind === kind && line.source === source;
            }
            if (filter === "short") {
                return line.short;
            }
            return true;
        });
    }

    get lineFilterLabel() {
        const [, kind, source] = this.state.lineFilter.split(":");
        return ((kind === "in" ? IN_LABELS : OUT_LABELS)[source] || "").toLowerCase();
    }

    get statusInfo() {
        return STATUS_INFO[this.state.forecast.status];
    }

    isSelected(id) {
        return this.state.whIds.includes(id);
    }

    get variantItems() {
        return [
            { id: 0, label: _t("All variants"), onSelected: () => this.setVariant(0) },
            ...this.state.variants.map((v) => ({
                id: v.id, label: v.display_name, onSelected: () => this.setVariant(v.id),
            })),
        ];
    }

    get variantLabel() {
        const variant = this.state.variants.find((v) => v.id === this.state.variantId);
        return variant ? variant.display_name : _t("All variants");
    }

    get ruleLines() {
        return this.state.forecast.rules.map((rule) => ({
            ...rule,
            snoozed: rule.snoozed_until && rule.snoozed_until >= this.state.forecast.today.toISODate(),
        }));
    }

    // ------------------------------------------------------------------
    // user actions
    // ------------------------------------------------------------------

    rememberInContext() {
        Object.assign(this.context, {
            prisma_range: this.state.range,
            prisma_history: this.state.historyDays,
            prisma_draft: this.state.includeDraft,
            prisma_variant_id: this.state.variantId,
            prisma_warehouse_ids: [...this.state.whIds],
            warehouse_id: this.state.whIds[0],
        });
    }

    setRange(days) {
        this.state.range = days;
        this.rememberInContext();
        this.recompute();
    }

    async setHistory(days) {
        this.state.historyDays = days;
        this.rememberInContext();
        await this.load();
    }

    async toggleDraft() {
        this.state.includeDraft = !this.state.includeDraft;
        this.rememberInContext();
        await this.load();
    }

    toggleTrend() {
        this.state.showTrend = !this.state.showTrend;
    }

    setTab(tab) {
        this.state.tab = tab;
    }

    setLineFilter(filter) {
        this.state.tab = "timeline";
        this.state.lineFilter = this.state.lineFilter === filter ? "all" : filter;
        this.scrollToTimeline();
    }

    scrollToTimeline() {
        const el = document.querySelector(".o_pfx_documents");
        if (el && el.scrollIntoView) {
            el.scrollIntoView({ block: "start", behavior: "instant" });
        }
    }

    async setWarehouses(ids) {
        if (!ids.length) {
            return;
        }
        this.state.whIds = ids;
        this.rememberInContext();
        await this.load();
    }

    async toggleWarehouse(id) {
        const ids = this.isSelected(id)
            ? this.state.whIds.filter((x) => x !== id)
            : [...this.state.whIds, id];
        await this.setWarehouses(ids);
    }

    async onlyWarehouse(id) {
        await this.setWarehouses([id]);
    }

    async allWarehouses() {
        await this.setWarehouses(this.state.warehouses.map((w) => w.id));
    }

    async setVariant(id) {
        this.state.variantId = id;
        this.rememberInContext();
        await this.load();
    }

    reloadReport = async () => {
        await this.load();
    };

    async openClassic() {
        return this.action.doAction({
            type: "ir.actions.client",
            tag: "stock_forecasted",
            name: this.title,
            context: { ...this.context, prisma_classic: true },
        }, { stackPosition: "replaceCurrentAction" });
    }

    openView = (resModel, view, resId = false, domain = false) => {
        const views = [[false, view]];
        if (view !== "form") {
            views.push([false, "form"]);
        }
        return this.action.doAction({
            type: "ir.actions.act_window",
            res_model: resModel,
            views,
            view_mode: view,
            res_id: resId,
            domain,
        });
    };

    openLine(line) {
        if (line.pickingId) {
            return this.openView("stock.picking", "form", line.pickingId);
        }
        return this.openView("stock.move", "form", line.id);
    }

    async openQuants() {
        const action = await this.orm.call("product.product", "action_open_quants", [this.productIds]);
        if (action.help) {
            action.help = markup(action.help);
        }
        return this.action.doAction(action);
    }

    openWarehouse(row) {
        return this.onlyWarehouse(row.warehouse.id);
    }

    get moveContext() {
        return { ...user.context, create: false };
    }

    openMoves(name, domain) {
        return this.action.doAction({
            type: "ir.actions.act_window",
            name,
            res_model: "stock.move",
            views: [[false, "list"], [false, "form"]],
            domain,
            context: this.moveContext,
        });
    }

    openMoveIds(name, ids) {
        return this.openMoves(name, [["id", "in", ids]]);
    }

    get viewIds() {
        return this.selectedWarehouses.map((w) => w.view_location_id[0]);
    }

    openDone(kind) {
        const f = this.state.forecast;
        const since = f.today.minus({ days: this.state.historyDays - 1 }).toUTC().toFormat("yyyy-MM-dd HH:mm:ss");
        const base = [["product_id", "in", this.productIds], ["state", "=", "done"], ["date", ">=", since]];
        const views = this.viewIds;
        const domains = {
            sold: [...base, ["location_id", "child_of", views], ["location_dest_id.usage", "in", ["customer", "production"]]],
            returns: [...base, ["location_dest_id", "child_of", views], ["location_id.usage", "=", "customer"]],
            received: [...base, ["location_dest_id", "child_of", views], ["location_id.usage", "=", "supplier"]],
        };
        const names = { sold: _t("Shipped and used"), returns: _t("Customer returns"), received: _t("Received from vendors") };
        return this.openMoves(names[kind], domains[kind]);
    }

    openReserved() {
        return this.openMoves(_t("Reserved"), [
            ["product_id", "in", this.productIds], ["state", "in", ["assigned", "partially_available"]],
            ["location_id", "child_of", this.viewIds],
        ]);
    }

    openLocation(row) {
        return this.action.doAction({
            type: "ir.actions.act_window",
            name: row.name,
            res_model: "stock.quant",
            views: [[false, "list"]],
            domain: [["product_id", "in", this.productIds], ["location_id", "=", row.id]],
            context: { ...user.context, create: false },
        });
    }

    openVendor(row) {
        return this.openView("product.supplierinfo", "form", row.id);
    }

    openCustomers() {
        const ids = this.state.data.customerIds;
        return this.action.doAction({
            type: "ir.actions.act_window",
            name: _t("Customers"),
            res_model: "res.partner",
            views: [[false, "list"], [false, "form"]],
            domain: [["id", "in", ids]],
        });
    }

    openLots() {
        return this.action.doAction({
            type: "ir.actions.act_window",
            name: _t("Lots and serial numbers"),
            res_model: "stock.quant",
            views: [[false, "list"]],
            domain: [["product_id", "in", this.productIds], ["location_id", "child_of", this.viewIds],
                ["location_id.usage", "=", "internal"], ["lot_id", "!=", false]],
            context: { ...user.context, create: false },
        });
    }

    openProduct() {
        if (this.resModel === "product.product" || this.state.variantId) {
            return this.openView("product.product", "form", this.state.variantId || this.productId);
        }
        return this.openView("product.template", "form", this.productId);
    }

    formatPct(value) {
        return `${Math.round((value || 0) * 100)}%`;
    }

    formatDays(value) {
        if (value >= NO_DEMAND_COVER) {
            return _t("No demand");
        }
        return _t("%s days", formatFloat(value, { digits: [16, value < 10 ? 1 : 0] }));
    }

    get statusText() {
        const f = this.state.forecast;
        const uom = this.state.uom;
        if (f.status === "critical") {
            return f.stockout
                ? _t("Stock runs out on %s, before a new order can arrive.", this.formatDay(f.stockout))
                : _t("Forecast is below zero.");
        }
        if (f.status === "order") {
            return _t("Below the minimum of the reordering rule: %s %s to order.", this.formatQty(f.toOrder), uom);
        }
        if (f.status === "soon") {
            return _t("Stock lasts %s, order by %s.", this.formatDays(f.cover), this.formatDay(f.orderBy));
        }
        if (f.status === "overstock") {
            return _t("More stock than needed: %s %s above the target.", this.formatQty(f.overstock), uom);
        }
        if (f.status === "nodemand") {
            return f.onHand > 0 ? _t("Nothing shipped in the period while stock is on hand.") : _t("No stock and no demand.");
        }
        return _t("Stock covers demand for %s.", this.formatDays(f.cover));
    }

    async orderRules() {
        const ids = this.state.forecast.rules.map((r) => r.id);
        const action = await this.orm.call("stock.warehouse.orderpoint", "action_replenish", [ids], {
            context: user.context,
        });
        if (action) {
            await this.action.doAction(action);
        }
        await this.load();
    }

    snoozeRules() {
        const ids = this.state.forecast.rules.map((r) => r.id);
        return this.action.doAction("stock.action_orderpoint_snooze", {
            additionalContext: { default_orderpoint_ids: ids },
            onClose: () => this.load(),
        });
    }

    openRules() {
        const f = this.state.forecast;
        return this.action.doAction({
            type: "ir.actions.act_window",
            name: _t("Reordering Rules"),
            res_model: "stock.warehouse.orderpoint",
            views: [[false, "list"]],
            domain: [["product_id", "in", this.productIds]],
            context: {
                default_product_id: this.productIds[0],
                default_warehouse_id: this.warehouse.id,
                default_product_min_qty: f.rules.length ? undefined : Math.ceil(f.reorderPoint),
                default_product_max_qty: f.rules.length ? undefined : Math.ceil(f.reorderPoint + Math.max(f.eoq, f.daily * 30)),
                
            },
        }, { onClose: () => this.load() });
    }

    replenish(quantity) {
        const context = { ...user.context, default_warehouse_id: this.warehouse.id };
        if (this.productIds.length === 1) {
            context.default_product_id = this.productIds[0];
        } else {
            context.default_product_tmpl_id = this.productId;
        }
        if (quantity) {
            context.default_quantity = quantity;
        }
        return this.action.doAction({
            res_model: "product.replenish",
            name: _t("Product Replenish"),
            type: "ir.actions.act_window",
            views: [[false, "form"]],
            target: "new",
            context,
        }, { onClose: (res) => (res?.special || res?.dismiss ? null : this.load()) });
    }

    async refreshRules() {
        const ids = this.state.forecast.rules.map((r) => r.id);
        if (ids.length) {
            await edition.refreshOrderpoints(this.orm, ids);
        }
        await this.load();
        this.notification.add(_t("Forecast refreshed"), { type: "success" });
    }
}

registry.category("actions").add("stock_forecasted", PrismaForecastAction, { force: true });
