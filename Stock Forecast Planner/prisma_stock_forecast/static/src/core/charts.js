import { _t } from "@web/core/l10n/translation";
import { useChart } from "@web/core/utils/chart_hook";
import { Component, t, useProps } from "@odoo/owl";

const PURPLE = "#714B67";
const TEAL = "#017E84";
const RED = "#D44C59";
const GREEN = "#28A745";
const AMBER = "#E9A23B";
const GREY = "#8F959E";

function cssVar(name, fallback) {
    const value = getComputedStyle(document.documentElement).getPropertyValue(name);
    return (value && value.trim()) || fallback;
}

/** Vertical markers (today and end of lead time) and a red band under zero. */
const markersPlugin = {
    id: "prismaForecastMarkers",
    beforeDatasetsDraw(chart, args, options) {
        const { ctx, chartArea, scales } = chart;
        if (!scales.y || !chartArea) {
            return;
        }
        const zero = scales.y.getPixelForValue(0);
        if (zero < chartArea.bottom) {
            ctx.save();
            ctx.fillStyle = "rgba(212, 76, 89, 0.07)";
            const top = Math.max(zero, chartArea.top);
            ctx.fillRect(chartArea.left, top, chartArea.right - chartArea.left, chartArea.bottom - top);
            ctx.restore();
        }
    },
    afterDatasetsDraw(chart, args, options) {
        const { ctx, chartArea, scales } = chart;
        let index = 0;
        for (const marker of options.markers || []) {
            const x = scales.x.getPixelForValue(marker.x);
            if (x < chartArea.left || x > chartArea.right) {
                continue;
            }
            ctx.save();
            ctx.strokeStyle = marker.color;
            ctx.lineWidth = 1.5;
            ctx.setLineDash(marker.dash || []);
            ctx.beginPath();
            ctx.moveTo(x, chartArea.top);
            ctx.lineTo(x, chartArea.bottom);
            ctx.stroke();
            ctx.setLineDash([]);
            ctx.fillStyle = marker.color;
            ctx.font = "600 11px sans-serif";
            ctx.textAlign = x > chartArea.right - 80 ? "right" : "left";
            ctx.fillText(marker.label, x + (ctx.textAlign === "left" ? 5 : -5), chartArea.top + 12 + 14 * index);
            index++;
            ctx.restore();
        }
    },
};

export class ForecastChart extends Component {
    static template = "prisma_stock_forecast.ForecastChart";

    props = useProps({
        forecast: t.object(),
        showTrend: t.boolean(),
        uom: t.string().optional(),
        formatQty: t.function(),
    });

    setup() {
        this.chart = useChart(() => this.getConfig());
    }

    getConfig() {
        const f = this.props.forecast;
        const textColor = cssVar("--o-main-text-color", "#374151");
        const gridColor = "rgba(0, 0, 0, 0.06)";
        const datasets = [{
            label: _t("Projected stock"),
            data: f.points,
            stepped: "before",
            borderColor: PURPLE,
            borderWidth: 2.5,
            fill: { target: "origin", above: "rgba(113, 75, 103, 0.10)", below: "rgba(212, 76, 89, 0.18)" },
            pointRadius: (c) => (c.raw?.line ? 5 : 0),
            pointHoverRadius: (c) => (c.raw?.line ? 7 : 0),
            pointStyle: (c) => (c.raw?.line?.kind === "in" ? "triangle" : "rectRot"),
            pointBackgroundColor: (c) => (c.raw?.line?.kind === "in" ? GREEN : RED),
            pointBorderColor: "#fff",
            order: 1,
        }];
        const edges = [f.today.toMillis(), f.horizon.toMillis()];
        if (f.minQty) {
            datasets.push({
                label: _t("Minimum"),
                data: edges.map((x) => ({ x, y: f.minQty })),
                borderColor: AMBER, borderDash: [6, 4], borderWidth: 1.5, pointRadius: 0, fill: false, order: 3,
            });
        }
        if (f.maxQty) {
            datasets.push({
                label: _t("Maximum"),
                data: edges.map((x) => ({ x, y: f.maxQty })),
                borderColor: TEAL, borderDash: [6, 4], borderWidth: 1.5, pointRadius: 0, fill: false, order: 3,
            });
        }
        if (this.props.showTrend && f.trendPoints.length) {
            datasets.push({
                label: _t("If demand continues"),
                data: f.trendPoints,
                borderColor: GREY, borderDash: [2, 4], borderWidth: 2, pointRadius: 0, fill: false, order: 2,
            });
        }
        const markers = [{ x: f.today.toMillis(), label: _t("Today"), color: TEAL }];
        if (f.leadDays) {
            markers.push({
                x: f.today.plus({ days: f.leadDays }).toMillis(),
                label: _t("Lead time"), color: AMBER, dash: [4, 4],
            });
        }
        if (f.stockout && f.stockout <= f.horizon) {
            markers.push({ x: f.stockout.toMillis(), label: _t("Runs out"), color: RED, dash: [2, 3] });
        }
        const formatQty = this.props.formatQty;
        const uom = this.props.uom || "";
        return {
            type: "line",
            data: { datasets },
            plugins: [markersPlugin],
            options: {
                maintainAspectRatio: false,
                animation: false,
                interaction: { mode: "nearest", intersect: false, axis: "x" },
                scales: {
                    x: {
                        type: "time",
                        min: f.today.toMillis(),
                        max: f.horizon.toMillis(),
                        time: { tooltipFormat: "DD" },
                        grid: { color: gridColor },
                        ticks: { color: textColor, maxRotation: 0, autoSkipPadding: 18 },
                    },
                    y: {
                        grid: { color: gridColor },
                        ticks: { color: textColor, callback: (v) => formatQty(v) },
                        suggestedMin: 0,
                    },
                },
                plugins: {
                    legend: { position: "bottom", labels: { color: textColor, usePointStyle: true, boxHeight: 6 } },
                    prismaForecastMarkers: { markers },
                    tooltip: {
                        callbacks: {
                            label: (c) => {
                                const line = c.raw?.line;
                                const qty = `${formatQty(c.parsed.y)} ${uom}`;
                                if (!line) {
                                    return `${c.dataset.label}: ${qty}`;
                                }
                                const rows = (c.raw.lines || [line]).slice(0, 6).map((l) =>
                                    `${l.reference}: ${l.kind === "in" ? "+" : "\u2212"}${formatQty(l.qty)} ${uom}`);
                                if ((c.raw.lines || []).length > 6) {
                                    rows.push(_t("%s more", c.raw.lines.length - 6));
                                }
                                return [...rows, _t("Balance: %s", qty)];
                            },
                        },
                    },
                },
            },
        };
    }
}

export class DemandChart extends Component {
    static template = "prisma_stock_forecast.DemandChart";

    props = useProps({
        buckets: t.object(),
        daily: t.number(),
        formatQty: t.function(),
    });

    setup() {
        this.chart = useChart(() => this.getConfig());
    }

    getConfig() {
        const { unit, buckets } = this.props.buckets;
        const textColor = cssVar("--o-main-text-color", "#374151");
        const max = Math.max(...buckets.map((b) => b.qty), 0);
        const perBucket = this.props.daily * (unit === "month" ? 30 : 7);
        const formatQty = this.props.formatQty;
        return {
            type: "bar",
            data: {
                labels: buckets.map((b) => b.label),
                datasets: [
                    {
                        type: "bar",
                        label: unit === "month" ? _t("Shipped per month") : _t("Shipped per week"),
                        data: buckets.map((b) => b.qty),
                        backgroundColor: buckets.map((b) => (b.qty === max && max ? PURPLE : "rgba(113, 75, 103, 0.45)")),
                        borderRadius: 4,
                        maxBarThickness: 26,
                    },
                    {
                        type: "line",
                        label: _t("Average"),
                        data: buckets.map(() => perBucket),
                        borderColor: TEAL, borderDash: [5, 4], borderWidth: 1.5, pointRadius: 0,
                    },
                ],
            },
            options: {
                maintainAspectRatio: false,
                animation: false,
                scales: {
                    x: { grid: { display: false }, ticks: { color: textColor, maxRotation: 0, autoSkipPadding: 10 } },
                    y: { beginAtZero: true, grid: { color: "rgba(0,0,0,0.06)" },
                        ticks: { color: textColor, callback: (v) => formatQty(v) } },
                },
                plugins: {
                    legend: { display: false },
                    tooltip: { callbacks: { label: (c) => `${c.dataset.label}: ${formatQty(c.parsed.y)}` } },
                },
            },
        };
    }
}
