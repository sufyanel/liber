import { useChart } from "@web/core/utils/chart_hook";
import { Component, t, useProps } from "@odoo/owl";

// colours of Odoo's own dashboards
export const BLUE = "#4EA7F2";
export const BLUE_FILL = "rgba(78, 167, 242, 0.35)";
export const RED = "#EA6175";
export const GREEN = "#43C5B1";

function textColor() {
    const v = getComputedStyle(document.documentElement).getPropertyValue("--o-main-text-color");
    return (v && v.trim()) || "#555759";
}

/**
 * Chart card body in the style of the Dashboards app. The parent passes the
 * labels, datasets and a click handler that receives the index of the bar,
 * point or slice.
 */
export class PfdChart extends Component {
    static template = "prisma_stock_forecast.PfdChart";
    props = useProps({
        type: t.string(),
        labels: t.array(),
        datasets: t.array(),
        format: t.function().optional(),
        onSelect: t.function().optional(),
        horizontal: t.boolean().optional(false),
        legend: t.boolean().optional(false),
        height: t.number().optional(300),
    });

    setup() {
        this.chart = useChart(() => this.getConfig());
    }

    getConfig() {
        const color = textColor();
        const format = this.props.format || ((v) => v);
        const round = this.props.type === "doughnut";
        const indexAxis = this.props.horizontal ? "y" : "x";
        const valueAxis = this.props.horizontal ? "x" : "y";
        const options = {
            maintainAspectRatio: false,
            animation: false,
            indexAxis,
            onClick: (event, elements) => {
                if (elements.length && this.props.onSelect) {
                    this.props.onSelect(elements[0].index);
                }
            },
            onHover: (event, elements) => {
                event.native.target.style.cursor = elements.length && this.props.onSelect ? "pointer" : "default";
            },
            plugins: {
                legend: {
                    display: this.props.legend || round,
                    position: round ? "right" : "bottom",
                    labels: { color, boxWidth: 12, usePointStyle: round },
                },
                tooltip: {
                    callbacks: {
                        label: (c) => {
                            const value = round ? c.parsed : c.parsed[valueAxis];
                            return `${c.dataset.label || c.label}: ${format(value)}`;
                        },
                    },
                },
            },
        };
        if (!round) {
            options.scales = {
                [indexAxis]: { grid: { display: false }, ticks: { color, autoSkip: true, maxRotation: 0 } },
                [valueAxis]: {
                    beginAtZero: true,
                    border: { display: false },
                    grid: { color: "rgba(0, 0, 0, 0.06)" },
                    ticks: { color, callback: (v) => format(v), maxTicksLimit: 6 },
                },
            };
            if (this.props.datasets.some((d) => d.yAxisID === "y1")) {
                options.scales.y1 = {
                    position: "right",
                    beginAtZero: true,
                    border: { display: false },
                    grid: { display: false },
                    ticks: { color, callback: (v) => format(v), maxTicksLimit: 6 },
                };
            }
        } else {
            options.cutout = "62%";
        }
        return {
            type: this.props.type,
            data: { labels: this.props.labels, datasets: this.props.datasets },
            options,
        };
    }
}
