import { _t } from "@web/core/l10n/translation";
import { useChart } from "@web/core/utils/chart_hook";
import { Component, t, useProps } from "@odoo/owl";

const PURPLE = "#714B67";
const TEAL = "#017E84";
const RED = "#D44C59";
const GREY = "#ADB5BD";

function textColor() {
    const v = getComputedStyle(document.documentElement).getPropertyValue("--o-main-text-color");
    return (v && v.trim()) || "#495057";
}

/** Planned value in and out per week, with the projected stock value as a line. */
export class StockValueChart extends Component {
    static template = "prisma_stock_forecast.DashboardChart";
    props = useProps({
        weeks: t.array(),
        formatMoney: t.function(),
        onSelect: t.function(),
    });

    setup() {
        this.chart = useChart(() => this.getConfig());
    }

    getConfig() {
        const weeks = this.props.weeks;
        const money = this.props.formatMoney;
        const color = textColor();
        return {
            type: "bar",
            data: {
                labels: weeks.map((w) => w.start.toFormat("dd LLL")),
                datasets: [
                    { type: "line", label: _t("Stock value"), data: weeks.map((w) => w.value), borderColor: PURPLE,
                        backgroundColor: PURPLE, borderWidth: 2, pointRadius: 3, yAxisID: "y", order: 0, tension: 0 },
                    { label: _t("Receipts"), data: weeks.map((w) => w.inValue), backgroundColor: TEAL, yAxisID: "y", order: 1 },
                    { label: _t("Deliveries"), data: weeks.map((w) => -w.outValue), backgroundColor: GREY, yAxisID: "y", order: 1 },
                ],
            },
            options: {
                maintainAspectRatio: false,
                animation: false,
                onClick: (event, elements) => elements.length && this.props.onSelect(weeks[elements[0].index]),
                onHover: (event, elements) => {
                    event.native.target.style.cursor = elements.length ? "pointer" : "default";
                },
                scales: {
                    x: { stacked: true, grid: { display: false }, ticks: { color } },
                    y: { stacked: true, ticks: { color, callback: (v) => money(v) }, grid: { color: "rgba(0,0,0,0.05)" } },
                },
                plugins: {
                    legend: { position: "bottom", labels: { color, boxWidth: 12 } },
                    tooltip: { callbacks: { label: (c) => `${c.dataset.label}: ${money(Math.abs(c.parsed.y))}` } },
                },
            },
        };
    }
}

/** Number of products that go short for the first time in each coming week. */
export class ShortageChart extends Component {
    static template = "prisma_stock_forecast.DashboardChart";
    props = useProps({
        weeks: t.array(),
        selected: t.string().optional(),
        onSelect: t.function(),
    });

    setup() {
        this.chart = useChart(() => this.getConfig());
    }

    getConfig() {
        const weeks = this.props.weeks;
        const color = textColor();
        return {
            type: "bar",
            data: {
                labels: weeks.map((w) => w.start.toFormat("dd LLL")),
                datasets: [{
                    label: _t("Products going short"),
                    data: weeks.map((w) => w.shortages),
                    backgroundColor: weeks.map((w) => (w.key === this.props.selected ? PURPLE : RED)),
                    maxBarThickness: 28,
                }],
            },
            options: {
                maintainAspectRatio: false,
                animation: false,
                onClick: (event, elements) => elements.length && this.props.onSelect(weeks[elements[0].index]),
                onHover: (event, elements) => {
                    event.native.target.style.cursor = elements.length ? "pointer" : "default";
                },
                scales: {
                    x: { grid: { display: false }, ticks: { color } },
                    y: { beginAtZero: true, ticks: { color, precision: 0 }, grid: { color: "rgba(0,0,0,0.05)" } },
                },
                plugins: { legend: { display: false } },
            },
        };
    }
}

/** Value shipped per week over the history period. */
export class DemandHistoryChart extends Component {
    static template = "prisma_stock_forecast.DashboardChart";
    props = useProps({
        weeks: t.array(),
        formatMoney: t.function(),
    });

    setup() {
        this.chart = useChart(() => this.getConfig());
    }

    getConfig() {
        const weeks = this.props.weeks;
        const money = this.props.formatMoney;
        const color = textColor();
        return {
            type: "line",
            data: {
                labels: weeks.map((w) => w.label),
                datasets: [{
                    label: _t("Shipped at cost"), data: weeks.map((w) => w.qtyValue), borderColor: TEAL,
                    backgroundColor: "rgba(1, 126, 132, 0.08)", fill: "origin", pointRadius: 2, borderWidth: 2, tension: 0.2,
                }],
            },
            options: {
                maintainAspectRatio: false,
                animation: false,
                scales: {
                    x: { grid: { display: false }, ticks: { color, maxRotation: 0, autoSkipPadding: 12 } },
                    y: { beginAtZero: true, ticks: { color, callback: (v) => money(v) }, grid: { color: "rgba(0,0,0,0.05)" } },
                },
                plugins: { legend: { display: false },
                    tooltip: { callbacks: { label: (c) => money(c.parsed.y) } } },
            },
        };
    }
}
