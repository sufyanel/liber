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
import { StockForecasted } from "@stock/stock_forecasted/stock_forecasted";
import { ForecastedButtons } from "@stock/stock_forecasted/forecasted_buttons";
import { ForecastedDetails } from "@stock/stock_forecasted/forecasted_details";
import { Component, markup, onWillStart, proxy, useProps } from "@odoo/owl";

import { edition, pf } from "../core/edition";
import { ForecastChart, DemandChart } from "../core/charts";
import {
    NO_DEMAND_COVER,
    STATUS_INFO,
    computeForecast,
    loadForecastData,
    loadSettings,
} from "../core/forecast_data";

const RANGES = [30, 90, 180, 365];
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
    };

    props = useProps(standardActionServiceProps);

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.notification = useService("notification");
        this.RANGES = RANGES;
        this.HISTORY = HISTORY;
        this.STATUS_INFO = STATUS_INFO;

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
        this.isManager = await user.hasGroup("stock.group_stock_manager");
        const settings = await loadSettings(this.orm, user.activeCompany.id);
        this.state.settings = settings;
        this.state.classic = Boolean(this.context.prisma_classic) || !settings.newScreen || !this.productId;
        if (this.state.classic) {
            return;
        }
        this.state.range = this.context.prisma_range || settings.range;
        this.state.historyDays = this.context.prisma_history || settings.historyDays;
        this.state.includeDraft = this.context.prisma_draft ?? settings.includeDraft;
        this.state.warehouses = await this.orm.searchRead("stock.warehouse", [],
            ["id", "name", "code", "view_location_id", "lot_stock_id"]);
        if (!this.state.warehouses.length) {
            this.state.classic = true;
            return;
        }
        if (!this.context.warehouse_id || !this.state.warehouses.some((w) => w.id === this.context.warehouse_id)) {
            this.context.warehouse_id = this.state.warehouses[0].id;
        }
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
        } else {
            const [product] = await this.orm.read("product.product", [this.productId],
                ["display_name", "uom_id"]);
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

    get warehouse() {
        return this.state.warehouses.find((w) => w.id === this.context.warehouse_id) || this.state.warehouses[0];
    }

    async load() {
        this.state.loading = true;
        const reportModel = this.state.variantId || this.resModel === "product.product"
            ? "stock.forecasted_product_product" : "stock.forecasted_product_template";
        const docIds = this.state.variantId ? [this.state.variantId] : [this.productId];
        const context = { ...this.context, warehouse_id: this.warehouse.id };
        try {
            const [data, report] = await Promise.all([
                loadForecastData(this.orm, {
                    productIds: this.productIds,
                    warehouse: this.warehouse,
                    warehouses: this.state.warehouses,
                    includeDraft: this.state.includeDraft,
                    historyDays: this.state.historyDays,
                    context: user.context,
                }),
                this.orm.call(reportModel, "get_report_values", [], { context, docids: docIds }),
            ]);
            this.state.data = data;
            this.state.docs = {
                ...report.docs,
                precision: report.precision,
                lead_horizon_date: this.context.lead_horizon_date,
                qty_to_order: this.context.qty_to_order,
            };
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
        const forecast = computeForecast(this.state.data, {
            rangeDays: this.state.range,
            historyDays: this.state.historyDays,
            settings: this.state.settings,
        });
        // without a reordering rule, use the lead time of the routes
        if (!forecast.rules.length && this.state.docs?.product) {
            const delays = Object.values(this.state.docs.product)
                .map((p) => p.leadtime?.total_delay || 0);
            forecast.leadDays = delays.length ? Math.min(...delays) : 0;
            forecast.routeLead = true;
        }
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
        const products = Object.values(this.state.docs?.product || {});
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

    get kpis() {
        const f = this.state.forecast;
        const showValue = this.state.settings.showValue;
        const uom = this.state.uom;
        const q = (v) => `${this.formatQty(v)}`;
        const list = [
            {
                key: "onhand", icon: "inventory_2", label: _t("On Hand"), value: q(f.onHand), unit: uom,
                sub: showValue ? this.formatMoney(f.value) : "", click: () => this.openQuants(),
                tone: f.onHand < 0 ? "danger" : "",
            },
            {
                key: "free", icon: "lock", label: _t("Free to Use"), value: q(f.free), unit: uom,
                sub: f.reserved ? _t("%s reserved", q(f.reserved)) : _t("Nothing reserved"),
            },
            {
                key: "in", icon: "arrow_downward", label: _t("Incoming"), value: q(f.incoming), unit: uom,
                sub: f.lateReceipts ? _t("%s late", f.lateReceipts) : _t("On time"),
                tone: f.lateReceipts ? "warning" : "", click: () => this.setLineFilter("in"),
            },
            {
                key: "out", icon: "arrow_upward", label: _t("Outgoing"), value: q(f.outgoing), unit: uom,
                sub: f.lateDeliveries ? _t("%s late", f.lateDeliveries) : _t("On time"),
                tone: f.lateDeliveries ? "warning" : "", click: () => this.setLineFilter("out"),
            },
            {
                key: "forecast", icon: "show_chart", label: _t("Forecasted"), value: q(f.forecast), unit: uom,
                sub: f.lowest < 0 ? _t("Lowest point %s", q(f.lowest)) : _t("Never below zero"),
                tone: f.forecast < 0 ? "danger" : (f.lowest < 0 ? "warning" : "success"),
            },
            {
                key: "stockout", icon: "event_busy", label: _t("Runs Out"),
                value: f.stockout ? this.formatDay(f.stockout) : _t("Not expected"),
                sub: f.stockout ? this.relative(f.stockout) : _t("No shortage ahead"),
                tone: f.status === "critical" ? "danger" : (f.stockout ? "warning" : "success"),
            },
            {
                key: "receipt", icon: "local_shipping", label: _t("Next Receipt"),
                value: f.nextReceipt ? this.formatDay(f.nextReceipt.date) : _t("None planned"),
                sub: f.nextReceipt ? `+${q(f.nextReceipt.qty)} ${uom}, ${f.nextReceipt.reference}` : "",
                tone: f.nextReceipt?.late ? "warning" : "",
                click: f.nextReceipt ? () => this.openLine(f.nextReceipt) : null,
            },
            {
                key: "lead", icon: "schedule", label: _t("Lead Time"),
                value: _t("%s days", formatFloat(f.leadDays, { digits: [16, 0] })),
                sub: _t("Earliest arrival %s", this.formatDay(f.today.plus({ days: f.leadDays }))),
            },
        ];
        return list;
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
            if (filter === "short") {
                return line.short;
            }
            return true;
        });
    }

    get statusInfo() {
        return STATUS_INFO[this.state.forecast.status];
    }

    get warehouseItems() {
        return this.state.warehouses.map((w) => ({
            id: w.id,
            label: w.name,
            onSelected: () => this.setWarehouse(w.id),
        }));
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
    }

    async setWarehouse(id) {
        this.context.warehouse_id = id;
        await this.load();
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
        return this.setWarehouse(row.warehouse.id);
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
                default_product_min_qty: f.rules.length ? undefined : Math.ceil(f.daily * (f.leadDays + this.state.settings.soonDays)),
                search_default_warehouse_id: this.warehouse.id,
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
