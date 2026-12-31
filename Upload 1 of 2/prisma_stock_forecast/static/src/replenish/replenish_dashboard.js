import { _t } from "@web/core/l10n/translation";
import { useBus, useService } from "@web/core/utils/hooks";
import { formatMonetary } from "@web/views/fields/formatters";
import { user } from "@web/core/user";
import { Component, onMounted, onWillStart, proxy, t, useProps } from "@odoo/owl";

import { edition, pf } from "../core/edition";
import { STATUS_INFO } from "../core/forecast_data";

const TILES = [
    { key: "critical", filter: "prisma_critical", icon: "error", tone: "danger", label: _t("Critical"),
      help: _t("Short now or before a new order can arrive") },
    { key: "order", filter: "prisma_order", icon: "add_shopping_cart", tone: "warning", label: _t("Order now"),
      help: _t("Below the minimum of the rule") },
    { key: "soon", filter: "prisma_soon", icon: "hourglass_bottom", tone: "warning", label: _t("Running out soon"),
      help: _t("Stock lasts less than the lead time plus safety days") },
    { key: "late", filter: "prisma_late", icon: "local_shipping", tone: "info", label: _t("Late receipts"),
      help: _t("Products waiting for overdue receipts") },
    { key: "overstock", filter: "prisma_overstock", icon: "inventory_2", tone: "info", label: _t("Overstock"),
      help: _t("Stock lasts longer than the overstock days") },
];

const BAR_ORDER = ["critical", "order", "soon", "ok", "overstock", "nodemand"];

export class PrismaReplenishDashboard extends Component {
    static template = "prisma_stock_forecast.ReplenishDashboard";

    props = useProps({
        onRefresh: t.function(),
    });

    setup() {
        this.orm = useService("orm");
        this.TILES = TILES;
        this.STATUS_INFO = STATUS_INFO;
        this.state = proxy({ counts: {}, value: 0, total: 0, late: 0, currencyId: false, busy: false, open: true });
        try {
            this.state.open = window.localStorage.getItem("prisma_replenish_dashboard") !== "closed";
        } catch {
            this.state.open = true;
        }
        useBus(this.env.searchModel, "update", () => this.load());
        onWillStart(() => this.load());
        onMounted(() => this.refreshOnOpen());
    }

    async refreshOnOpen() {
        if (!edition.refreshOnOpenClient) {
            return;
        }
        const [company] = await this.orm.read("res.company", [user.activeCompany.id],
            [pf("forecast_refresh_on_open")]);
        if (company?.[pf("forecast_refresh_on_open")]) {
            await this.refresh();
        }
    }

    get baseDomain() {
        return this.env.searchModel.globalDomain || [];
    }

    async load() {
        const model = "stock.warehouse.orderpoint";
        const status = pf("status");
        const value = pf("order_value");
        const [groups, late, toOrder, company] = await Promise.all([
            this.orm.formattedReadGroup(model, this.baseDomain, [status], ["__count"]),
            this.orm.searchCount(model, [...this.baseDomain, [pf("late_receipts"), ">", 0]]),
            this.orm.formattedReadGroup(model, [...this.baseDomain, ["qty_to_order", ">", 0]], [], [`${value}:sum`]),
            this.orm.read("res.company", [user.activeCompany.id], ["currency_id"]),
        ]);
        const counts = {};
        let total = 0;
        for (const group of groups) {
            const key = group[status] || "none";
            counts[key] = group.__count;
            total += group.__count;
        }
        this.state.counts = counts;
        this.state.total = total;
        this.state.late = late;
        this.state.value = toOrder[0]?.[`${value}:sum`] || 0;
        this.state.currencyId = company[0]?.currency_id?.[0] || false;
    }

    count(tile) {
        return tile.key === "late" ? this.state.late : (this.state.counts[tile.key] || 0);
    }

    isActive(tile) {
        const item = this.env.searchModel.getSearchItems((i) => i.name === tile.filter)[0];
        return Boolean(item?.isActive);
    }

    toggle(tile) {
        const item = this.env.searchModel.getSearchItems((i) => i.name === tile.filter)[0];
        if (item) {
            this.env.searchModel.toggleSearchItem(item.id);
        }
    }

    get segments() {
        const total = this.state.total || 1;
        return BAR_ORDER.filter((key) => this.state.counts[key]).map((key) => ({
            key,
            ...STATUS_INFO[key],
            count: this.state.counts[key],
            pct: (this.state.counts[key] / total) * 100,
        }));
    }

    get valueText() {
        return formatMonetary(this.state.value, { currencyId: this.state.currencyId });
    }

    toggleOpen() {
        this.state.open = !this.state.open;
        try {
            window.localStorage.setItem("prisma_replenish_dashboard", this.state.open ? "open" : "closed");
        } catch {
            // storage not available
        }
    }

    async refresh() {
        this.state.busy = true;
        try {
            await this.props.onRefresh();
            await this.load();
        } finally {
            this.state.busy = false;
        }
    }
}
