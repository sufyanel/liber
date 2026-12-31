import { _t } from "@web/core/l10n/translation";
import { registry } from "@web/core/registry";
import { user } from "@web/core/user";
import { useService } from "@web/core/utils/hooks";
import { useChart } from "@web/core/utils/chart_hook";
import { formatDate, formatDateTime } from "@web/core/l10n/dates";
import { formatFloat, formatMonetary } from "@web/views/fields/formatters";
import { ControlPanel } from "@web/search/control_panel/control_panel";
import { Dropdown } from "@web/core/dropdown/dropdown";
import { standardActionServiceProps } from "@web/webclient/actions/action_plugin";
import { Component, onWillStart, proxy, t, useProps } from "@odoo/owl";

import { creditEdition as E } from "./credit_edition";

const { DateTime } = luxon;
const PAGE = 40;

export const ACCOUNT_STATUS = {
    hold: { label: _t("On hold"), tone: "danger", order: 1 },
    over: { label: _t("Over limit"), tone: "danger", order: 2 },
    overdue: { label: _t("Overdue"), tone: "warning", order: 3 },
    warning: { label: _t("Close to limit"), tone: "warning", order: 4 },
    ok: { label: _t("In good standing"), tone: "success", order: 5 },
    none: { label: _t("No limit"), tone: "muted", order: 6 },
};

const OUTCOMES = {
    blocked: { label: _t("Blocked"), color: "#D44C59" },
    held: { label: _t("Held"), color: "#E9A23B" },
    warned: { label: _t("Warned"), color: "#ADB5BD" },
    released: { label: _t("Released"), color: "#017E84" },
    passed: { label: _t("Passed"), color: "#28A745" },
};

const AGEING = [
    { key: "aged_current", label: _t("Not due") },
    { key: "aged_1_30", label: _t("1 to 30 days") },
    { key: "aged_31_60", label: _t("31 to 60 days") },
    { key: "aged_61_90", label: _t("61 to 90 days") },
    { key: "aged_90", label: _t("Over 90 days") },
];

const FOCUS = {
    all: { label: _t("All credit files"), test: () => true },
    over: { label: _t("Over limit"), test: (a) => a.status === "over" },
    warning: { label: _t("Close to limit"), test: (a) => a.status === "warning" },
    overdue: { label: _t("Paying late"), test: (a) => a.overdue > 0 },
    hold: { label: _t("On hold"), test: (a) => a.onHold },
    nolimit: { label: _t("No limit"), test: (a) => !a.limit },
    unallocated: { label: _t("Unallocated payments"), test: (a) => a.unallocated > 0 },
    review: { label: _t("Review due"), test: (a, today) => a.nextReview && a.nextReview <= today },
    attention: { label: _t("Needs attention"), test: (a) => ["over", "overdue", "hold"].includes(a.status) },
    pending: { label: _t("Waiting for approval"), test: (a) => a.pending > 0 },
    exposure: { label: _t("With exposure"), test: (a) => a.exposure > 0 },
};

const COLUMNS = [
    { key: "name", label: _t("Customer"), sort: (a) => a.name.toLowerCase(), align: "start" },
    { key: "salesperson", label: _t("Salesperson"), sort: (a) => (a.salesperson ? a.salesperson[1] : ""), align: "start" },
    { key: "policy", label: _t("Policy"), sort: (a) => (a.policy ? a.policy[1] : ""), align: "start" },
    { key: "limit", label: _t("Limit in use"), sort: (a) => a.limit },
    { key: "exposure", label: _t("Exposure"), sort: (a) => a.exposure },
    { key: "available", label: _t("Available"), sort: (a) => a.available },
    { key: "usage", label: _t("Used"), sort: (a) => a.usage },
    { key: "overdue", label: _t("Overdue"), sort: (a) => a.overdue },
    { key: "oldest", label: _t("Days late"), sort: (a) => a.oldest },
    { key: "status", label: _t("Status"), sort: (a) => ACCOUNT_STATUS[a.status]?.order || 9, align: "start" },
];

function textColor() {
    const v = getComputedStyle(document.documentElement).getPropertyValue("--o-main-text-color");
    return (v && v.trim()) || "#495057";
}

class AgeingChart extends Component {
    static template = "prisma_credit_control.CreditChart";
    props = useProps({ buckets: t.array(), money: t.function(), onSelect: t.function(), selected: t.string().optional() });

    setup() {
        this.chart = useChart(() => this.getConfig());
    }

    getConfig() {
        const colors = ["#017E84", "#E9A23B", "#E07A3F", "#D44C59", "#9B2C3B"];
        const color = textColor();
        const buckets = this.props.buckets;
        return {
            type: "bar",
            data: {
                labels: buckets.map((b) => b.label),
                datasets: [{
                    data: buckets.map((b) => b.amount),
                    backgroundColor: buckets.map((b, i) => (this.props.selected === b.key ? "#714B67" : colors[i])),
                    maxBarThickness: 46,
                }],
            },
            options: {
                maintainAspectRatio: false,
                animation: false,
                onClick: (event, elements) => elements.length && this.props.onSelect(buckets[elements[0].index]),
                onHover: (event, elements) => {
                    event.native.target.style.cursor = elements.length ? "pointer" : "default";
                },
                scales: {
                    x: { grid: { display: false }, ticks: { color } },
                    y: { beginAtZero: true, ticks: { color, callback: (v) => this.props.money(v) }, grid: { color: "rgba(0,0,0,0.05)" } },
                },
                plugins: { legend: { display: false },
                    tooltip: { callbacks: { label: (c) => this.props.money(c.parsed.y) } } },
            },
        };
    }
}

class ExposureChart extends Component {
    static template = "prisma_credit_control.CreditChart";
    props = useProps({ accounts: t.array(), money: t.function(), onSelect: t.function() });

    setup() {
        this.chart = useChart(() => this.getConfig());
    }

    getConfig() {
        const color = textColor();
        const list = this.props.accounts;
        return {
            type: "bar",
            data: {
                labels: list.map((a) => a.name),
                datasets: [
                    { label: _t("Exposure"), data: list.map((a) => a.exposure),
                        backgroundColor: list.map((a) => (a.limit && a.exposure > a.limit ? "#D44C59" : "#714B67")) },
                    { label: _t("Limit in use"), data: list.map((a) => a.limit), backgroundColor: "rgba(1, 126, 132, 0.35)" },
                ],
            },
            options: {
                indexAxis: "y",
                maintainAspectRatio: false,
                animation: false,
                onClick: (event, elements) => elements.length && this.props.onSelect(list[elements[0].index]),
                onHover: (event, elements) => {
                    event.native.target.style.cursor = elements.length ? "pointer" : "default";
                },
                scales: {
                    x: { beginAtZero: true, ticks: { color, callback: (v) => this.props.money(v) }, grid: { color: "rgba(0,0,0,0.05)" } },
                    y: { grid: { display: false }, ticks: { color, autoSkip: false,
                        callback(value) {
                            const label = this.getLabelForValue(value);
                            return label.length > 22 ? `${label.slice(0, 21)}…` : label;
                        } } },
                },
                plugins: { legend: { position: "bottom", labels: { color, boxWidth: 12 } },
                    tooltip: { callbacks: { label: (c) => `${c.dataset.label}: ${this.props.money(c.parsed.x)}` } } },
            },
        };
    }
}

class ChecksChart extends Component {
    static template = "prisma_credit_control.CreditChart";
    props = useProps({ days: t.array(), onSelect: t.function() });

    setup() {
        this.chart = useChart(() => this.getConfig());
    }

    getConfig() {
        const color = textColor();
        const days = this.props.days;
        return {
            type: "bar",
            data: {
                labels: days.map((d) => d.day.toFormat("dd LLL")),
                datasets: Object.entries(OUTCOMES).map(([key, info]) => ({
                    label: info.label, data: days.map((d) => d[key] || 0), backgroundColor: info.color, outcome: key,
                })),
            },
            options: {
                maintainAspectRatio: false,
                animation: false,
                onClick: (event, elements) => {
                    if (elements.length) {
                        const el = elements[0];
                        this.props.onSelect(days[el.index], Object.keys(OUTCOMES)[el.datasetIndex]);
                    }
                },
                onHover: (event, elements) => {
                    event.native.target.style.cursor = elements.length ? "pointer" : "default";
                },
                scales: {
                    x: { stacked: true, grid: { display: false }, ticks: { color, maxRotation: 0, autoSkipPadding: 10 } },
                    y: { stacked: true, beginAtZero: true, ticks: { color, precision: 0 }, grid: { color: "rgba(0,0,0,0.05)" } },
                },
                plugins: { legend: { position: "bottom", labels: { color, boxWidth: 12 } } },
            },
        };
    }
}

export class PrismaCreditDashboard extends Component {
    static template = "prisma_credit_control.CreditDashboard";
    static components = { ControlPanel, Dropdown, AgeingChart, ExposureChart, ChecksChart };

    props = useProps(standardActionServiceProps);

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.notification = useService("notification");
        this.STATUS = ACCOUNT_STATUS;
        this.COLUMNS = COLUMNS;
        this.OUTCOMES = OUTCOMES;
        const ctx = this.props.action.context || {};
        this.state = proxy({
            loading: true,
            data: null,
            salespersonId: ctx.prisma_credit_salesperson || 0,
            policyId: ctx.prisma_credit_policy || 0,
            focus: ctx.prisma_credit_focus || "",
            ageingFocus: "",
            search: "",
            sortKey: "exposure",
            sortAsc: false,
            page: 0,
            busy: false,
        });
        onWillStart(async () => {
            this.isAdmin = await user.hasGroup("base.group_system");
            await this.load();
        });
    }

    f(name) {
        return E.field(name);
    }

    async load() {
        this.state.loading = true;
        const f = (n) => E.field(n);
        const company = user.activeCompany.id;
        const since = DateTime.now().minus({ days: 29 }).startOf("day");
        const sinceStr = since.toUTC().toFormat("yyyy-MM-dd HH:mm:ss");
        const accountFields = ["partner_id", "salesperson_id", "effective_policy_id", "credit_limit", "extension_amount",
            "effective_limit", "on_hold", "hold_reason", "receivable", "unallocated", "uninvoiced", "draft_invoiced",
            "exposure", "available", "usage_percent", "overdue_amount", "oldest_overdue_days",
            "aged_current", "aged_1_30", "aged_31_60", "aged_61_90", "aged_90", "status", "next_review_date",
            "refreshed_on", "exempt"].map(f);
        const [companyRec, accounts, requests, events, extensions, policies] = await Promise.all([
            this.orm.read("res.company", [company], ["name", "currency_id"]),
            this.orm.searchRead(E.model("account"), [[f("company_id"), "=", company], [f("active"), "=", true]], accountFields, { limit: 10000 }),
            this.orm.searchRead(E.model("request"), [[f("company_id"), "=", company], [f("state"), "=", "pending"]],
                [f("name"), f("partner_id"), f("account_id"), f("amount"), f("excess"), f("request_type"), f("document_name"),
                    f("sale_order_id"), "create_date", f("can_decide")], { order: "create_date desc", limit: 500 }),
            this.orm.searchRead(E.model("event"), [[f("company_id"), "=", company], ["create_date", ">=", sinceStr]],
                [f("partner_id"), f("account_id"), f("outcome"), f("amount"), f("document_name"), f("checkpoint"), f("res_model"), f("res_id"), "create_date"],
                { order: "create_date desc", limit: 5000 }),
            this.orm.searchCount(E.model("extension"), [[f("company_id"), "=", company], [f("state"), "=", "approved"]]),
            this.orm.searchRead(E.model("policy"), [[f("company_id"), "=", company]], [E.field("name")]),
        ]);
        const today = DateTime.now().startOf("day");
        const pendingBy = {};
        for (const r of requests) {
            const acc = r[f("account_id")];
            if (acc) {
                pendingBy[acc[0]] = (pendingBy[acc[0]] || 0) + 1;
            }
        }
        const rows = accounts.map((a) => ({
            id: a.id,
            partner: a[f("partner_id")],
            name: a[f("partner_id")] ? a[f("partner_id")][1] : "",
            salesperson: a[f("salesperson_id")],
            policy: a[f("effective_policy_id")],
            limit: a[f("effective_limit")] || 0,
            ownLimit: a[f("credit_limit")] || 0,
            extension: a[f("extension_amount")] || 0,
            onHold: a[f("on_hold")],
            holdReason: a[f("hold_reason")],
            receivable: a[f("receivable")] || 0,
            unallocated: Math.abs(a[f("unallocated")] || 0),
            uninvoiced: a[f("uninvoiced")] || 0,
            exposure: a[f("exposure")] || 0,
            available: a[f("available")] || 0,
            usage: a[f("usage_percent")] || 0,
            overdue: a[f("overdue_amount")] || 0,
            oldest: a[f("oldest_overdue_days")] || 0,
            ageing: Object.fromEntries(AGEING.map((b) => [b.key, a[f(b.key)] || 0])),
            status: a[f("status")] || "none",
            nextReview: a[f("next_review_date")] ? DateTime.fromISO(a[f("next_review_date")]) : null,
            refreshed: a[f("refreshed_on")],
            exempt: a[f("exempt")],
            pending: pendingBy[a.id] || 0,
        }));
        const days = [];
        for (let d = since; d <= today; d = d.plus({ days: 1 })) {
            days.push({ day: d, key: d.toISODate() });
        }
        const byDay = Object.fromEntries(days.map((d) => [d.key, d]));
        for (const e of events) {
            const day = DateTime.fromSQL(e.create_date, { zone: "utc" }).setZone("default").toISODate();
            if (byDay[day]) {
                const outcome = e[f("outcome")];
                byDay[day][outcome] = (byDay[day][outcome] || 0) + 1;
            }
        }
        this.state.data = {
            company: companyRec[0],
            currencyId: companyRec[0].currency_id[0],
            today,
            rows,
            requests: requests.map((r) => ({
                id: r.id, name: r[f("name")], partner: r[f("partner_id")], account: r[f("account_id")],
                amount: r[f("amount")] || 0, excess: r[f("excess")] || 0, type: r[f("request_type")],
                document: r[f("document_name")], order: r[f("sale_order_id")],
                date: DateTime.fromSQL(r.create_date, { zone: "utc" }).setZone("default"), canDecide: r[f("can_decide")],
            })),
            events: events.map((e) => ({
                id: e.id, partner: e[f("partner_id")], account: e[f("account_id")], outcome: e[f("outcome")],
                amount: e[f("amount")] || 0, document: e[f("document_name")], checkpoint: e[f("checkpoint")],
                resModel: e[f("res_model")], resId: e[f("res_id")],
                date: DateTime.fromSQL(e.create_date, { zone: "utc" }).setZone("default"),
            })),
            extensions,
            policies: policies.map((p) => ({ id: p.id, name: p[E.field("name")] })),
            days,
            refreshedAt: (() => {
                const oldest = rows.map((r) => r.refreshed).filter(Boolean).sort()[0];
                return oldest ? DateTime.fromSQL(oldest, { zone: "utc" }).setZone("default") : null;
            })(),
        };
        this.state.page = 0;
        this.state.loading = false;
    }

    // ------------------------------------------------------------------
    // formatting
    // ------------------------------------------------------------------

    money(value) {
        return formatMonetary(value || 0, { currencyId: this.state.data?.currencyId, digits: [16, 0] });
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

    pct(value) {
        return `${formatFloat(value || 0, { digits: [16, 0] })}%`;
    }

    day(value) {
        return value ? formatDate(value) : "";
    }

    when(value) {
        return value ? formatDateTime(value) : "";
    }

    // ------------------------------------------------------------------
    // figures
    // ------------------------------------------------------------------

    get rows() {
        let rows = this.state.data.rows;
        if (this.state.salespersonId) {
            rows = rows.filter((r) => r.salesperson && r.salesperson[0] === this.state.salespersonId);
        }
        if (this.state.policyId) {
            rows = rows.filter((r) => r.policy && r.policy[0] === this.state.policyId);
        }
        return rows;
    }

    get totals() {
        const rows = this.rows;
        const sum = (k) => rows.reduce((t, r) => t + (r[k] || 0), 0);
        const limited = rows.filter((r) => r.limit);
        const limitTotal = limited.reduce((t, r) => t + r.limit, 0);
        const usedTotal = limited.reduce((t, r) => t + Math.max(r.exposure, 0), 0);
        const ids = new Set(rows.map((r) => r.id));
        const requests = this.state.data.requests.filter((r) => !r.account || ids.has(r.account[0]));
        const events = this.state.data.events.filter((e) => !e.account || ids.has(e.account[0]));
        return {
            exposure: sum("exposure"),
            receivable: sum("receivable"),
            uninvoiced: sum("uninvoiced"),
            unallocated: sum("unallocated"),
            limit: limitTotal,
            usage: limitTotal ? (usedTotal / limitTotal) * 100 : 0,
            overdue: sum("overdue"),
            customers: rows.length,
            over: rows.filter((r) => r.status === "over").length,
            warning: rows.filter((r) => r.status === "warning").length,
            late: rows.filter((r) => r.overdue > 0).length,
            hold: rows.filter((r) => r.onHold).length,
            nolimit: rows.filter((r) => !r.limit).length,
            review: rows.filter((r) => r.nextReview && r.nextReview <= this.state.data.today).length,
            pendingCount: requests.length,
            pendingAmount: requests.reduce((t, r) => t + r.amount, 0),
            heldOrders: requests.filter((r) => r.order).length,
            stopped: events.filter((e) => ["held", "blocked"].includes(e.outcome)).length,
            released: events.filter((e) => e.outcome === "released").length,
            requests,
            events,
        };
    }

    get kpis() {
        const t = this.totals;
        return [
            { key: "exposure", label: _t("Exposure"), value: this.money(t.exposure),
                note: _t("%s owed, %s ordered", this.moneyShort(t.receivable), this.moneyShort(t.uninvoiced)) },
            { key: "all", label: _t("Limits in use"), value: this.money(t.limit),
                note: _t("%s used", this.pct(t.usage)), tone: t.usage > 100 ? "danger" : "" },
            { key: "overdue", label: _t("Overdue"), value: this.money(t.overdue), tone: t.overdue ? "danger" : "",
                note: _t("%s customers paying late", t.late) },
            { key: "unallocated", label: _t("Unallocated payments"), value: this.money(t.unallocated),
                note: _t("Received, not matched to invoices") },
            { key: "over", label: _t("Over limit"), value: t.over, tone: t.over ? "danger" : "", note: _t("Customers") },
            { key: "warning", label: _t("Close to limit"), value: t.warning, tone: t.warning ? "warning" : "", note: _t("Customers") },
            { key: "hold", label: _t("On hold"), value: t.hold, tone: t.hold ? "danger" : "", note: _t("Customers") },
            { key: "pending", label: _t("Waiting for approval"), value: t.pendingCount, tone: t.pendingCount ? "warning" : "",
                note: t.pendingCount ? _t("%s, %s orders held", this.money(t.pendingAmount), t.heldOrders) : _t("Nothing waiting") },
            { key: "nolimit", label: _t("No limit"), value: t.nolimit, note: _t("Customers") },
            { key: "review", label: _t("Reviews due"), value: t.review, tone: t.review ? "warning" : "", note: _t("Credit files") },
            { key: "stopped", label: _t("Stopped"), value: t.stopped, note: _t("Last 30 days, %s released", t.released) },
            { key: "extensions", label: _t("Temporary increases"), value: this.state.data.extensions, note: _t("Active now") },
        ];
    }

    get ageing() {
        return AGEING.map((b) => ({ ...b, amount: this.rows.reduce((t, r) => t + r.ageing[b.key], 0) }));
    }

    get topExposure() {
        return [...this.rows].filter((r) => r.exposure > 0).sort((a, b) => b.exposure - a.exposure).slice(0, 10);
    }

    get statusList() {
        const rows = this.rows;
        const total = rows.length || 1;
        return Object.entries(ACCOUNT_STATUS).map(([key, info]) => {
            const list = rows.filter((r) => r.status === key);
            return { key, ...info, count: list.length, exposure: list.reduce((t, r) => t + r.exposure, 0), pct: (list.length / total) * 100 };
        }).filter((s) => s.count);
    }

    get attention() {
        return this.rows.filter((r) => ["over", "overdue", "hold"].includes(r.status))
            .sort((a, b) => b.exposure - a.exposure).slice(0, 10);
    }

    get recentEvents() {
        return this.totals.events.slice(0, 10);
    }

    get filteredRows() {
        let rows = this.rows;
        if (this.state.focus && FOCUS[this.state.focus]) {
            rows = rows.filter((r) => FOCUS[this.state.focus].test(r, this.state.data.today));
        }
        if (this.state.ageingFocus) {
            rows = rows.filter((r) => r.ageing[this.state.ageingFocus] > 0);
        }
        const term = this.state.search.trim().toLowerCase();
        if (term) {
            rows = rows.filter((r) => r.name.toLowerCase().includes(term));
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
        return this.filteredRows.slice(this.state.page * PAGE, (this.state.page + 1) * PAGE);
    }

    get pageInfo() {
        const total = this.filteredRows.length;
        return { start: total ? this.state.page * PAGE + 1 : 0, end: Math.min((this.state.page + 1) * PAGE, total), total,
            hasPrev: this.state.page > 0, hasNext: (this.state.page + 1) * PAGE < total };
    }

    get activeFilters() {
        const list = [];
        if (this.state.focus && FOCUS[this.state.focus]) {
            list.push({ key: "focus", label: FOCUS[this.state.focus].label });
        }
        if (this.state.ageingFocus) {
            list.push({ key: "ageing", label: AGEING.find((b) => b.key === this.state.ageingFocus).label });
        }
        return list;
    }

    get salespersonItems() {
        const seen = new Map();
        for (const r of this.state.data.rows) {
            if (r.salesperson) {
                seen.set(r.salesperson[0], r.salesperson[1]);
            }
        }
        return [{ id: 0, label: _t("All salespeople"), onSelected: () => this.setSalesperson(0) },
            ...[...seen.entries()].sort((a, b) => a[1].localeCompare(b[1]))
                .map(([id, name]) => ({ id, label: name, onSelected: () => this.setSalesperson(id) }))];
    }

    get policyItems() {
        return [{ id: 0, label: _t("All policies"), onSelected: () => this.setPolicy(0) },
            ...this.state.data.policies.map((p) => ({ id: p.id, label: p.name, onSelected: () => this.setPolicy(p.id) }))];
    }

    get salespersonLabel() {
        const item = this.salespersonItems.find((i) => i.id === this.state.salespersonId);
        return item ? item.label : _t("All salespeople");
    }

    get policyLabel() {
        const p = this.state.data.policies.find((x) => x.id === this.state.policyId);
        return p ? p.name : _t("All policies");
    }

    cell(row, key) {
        switch (key) {
            case "salesperson":
                return row.salesperson ? row.salesperson[1] : "";
            case "policy":
                return row.policy ? row.policy[1] : "";
            case "usage":
                return row.limit ? this.pct(row.usage) : "";
            case "oldest":
                return row.oldest || "";
            case "limit":
                return row.limit ? this.money(row.limit) : _t("None");
            case "available":
                return row.limit ? this.money(row.available) : "";
            default:
                return this.money(row[key]);
        }
    }

    cellClass(row, key) {
        if (key === "available" && row.limit && row.available < 0) {
            return "text-danger";
        }
        if ((key === "overdue" || key === "oldest") && row.overdue > 0) {
            return "text-danger";
        }
        if (key === "usage" && row.usage > 100) {
            return "text-danger fw-bold";
        }
        return "";
    }

    // ------------------------------------------------------------------
    // actions
    // ------------------------------------------------------------------

    remember() {
        Object.assign(this.props.action.context || {}, {
            prisma_credit_salesperson: this.state.salespersonId,
            prisma_credit_policy: this.state.policyId,
            prisma_credit_focus: this.state.focus,
        });
    }

    setSalesperson(id) {
        this.state.salespersonId = id;
        this.state.page = 0;
        this.remember();
    }

    setPolicy(id) {
        this.state.policyId = id;
        this.state.page = 0;
        this.remember();
    }

    scrollToTable() {
        document.querySelector(".o_pcd_files")?.scrollIntoView({ behavior: "smooth", block: "start" });
    }

    onKpi(key) {
        if (key === "stopped") {
            return this.openEvents(["held", "blocked"]);
        }
        if (key === "extensions") {
            return this.openAction(E.extensionAction, [[E.field("state"), "=", "approved"]]);
        }
        if (key === "pending") {
            return this.openPending();
        }
        this.setFocus(key === "exposure" ? "exposure" : key);
    }

    setFocus(key) {
        this.state.focus = this.state.focus === key ? "" : key;
        this.state.page = 0;
        this.remember();
        this.scrollToTable();
    }

    selectAgeing = (bucket) => {
        this.state.ageingFocus = this.state.ageingFocus === bucket.key ? "" : bucket.key;
        this.state.page = 0;
        this.scrollToTable();
    };

    selectAccount = (row) => this.openAccount(row);

    selectChecks = (day, outcome) => {
        const start = day.day.toUTC().toFormat("yyyy-MM-dd HH:mm:ss");
        const end = day.day.plus({ days: 1 }).toUTC().toFormat("yyyy-MM-dd HH:mm:ss");
        return this.openAction(E.eventAction, [[E.field("outcome"), "=", outcome], ["create_date", ">=", start], ["create_date", "<", end]]);
    };

    clearFilter(key) {
        if (key === "focus") {
            this.state.focus = "";
        } else {
            this.state.ageingFocus = "";
        }
        this.state.page = 0;
    }

    clearAll() {
        this.state.focus = "";
        this.state.ageingFocus = "";
        this.state.search = "";
        this.state.page = 0;
    }

    sortBy(key) {
        if (this.state.sortKey === key) {
            this.state.sortAsc = !this.state.sortAsc;
        } else {
            this.state.sortKey = key;
            this.state.sortAsc = ["name", "salesperson", "policy", "status"].includes(key);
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

    async openAction(xmlid, domain, name) {
        const action = await this.action.loadAction(xmlid);
        return this.action.doAction({
            ...action,
            name: name || action.name,
            domain: [[E.field("company_id"), "=", user.activeCompany.id], ...domain],
        });
    }

    openAccount(row) {
        return this.action.doAction({
            type: "ir.actions.act_window", res_model: E.model("account"), res_id: row.id,
            views: [[false, "form"]], target: "current",
        });
    }

    openAccounts() {
        return this.openAction(E.accountAction, [["id", "in", this.filteredRows.map((r) => r.id)]]);
    }

    openRequest(request) {
        return this.action.doAction({
            type: "ir.actions.act_window", res_model: E.model("request"), res_id: request.id,
            views: [[false, "form"]],
        }, { onClose: () => this.load() });
    }

    openPending() {
        return this.openAction(E.requestAction, [[E.field("state"), "=", "pending"]]);
    }

    openEvents(outcomes) {
        const since = this.state.data.today.minus({ days: 29 }).toUTC().toFormat("yyyy-MM-dd HH:mm:ss");
        return this.openAction(E.eventAction, [[E.field("outcome"), "in", outcomes], ["create_date", ">=", since]]);
    }

    openEvent(event) {
        if (event.resModel && event.resId) {
            return this.action.doAction({
                type: "ir.actions.act_window", res_model: event.resModel, res_id: event.resId, views: [[false, "form"]],
            });
        }
        return this.action.doAction({
            type: "ir.actions.act_window", res_model: E.model("event"), res_id: event.id, views: [[false, "form"]],
        });
    }

    openPolicies() {
        return this.action.doAction(E.policyAction);
    }

    openSettings() {
        return this.action.doAction(E.settingsAction);
    }

    async refresh() {
        this.state.busy = true;
        try {
            await E.refresh(this.orm);
            await this.load();
            this.notification.add(_t("Credit figures refreshed"), { type: "success" });
        } finally {
            this.state.busy = false;
        }
    }

    exportCsv() {
        const head = ["Customer", "Salesperson", "Policy", "Limit in use", "Exposure", "Owed", "Ordered", "Unallocated",
            "Available", "Used %", "Overdue", "Days late", "Not due", "1-30", "31-60", "61-90", "90+", "Status"];
        const esc = (v) => `"${String(v ?? "").replace(/"/g, '""')}"`;
        const r2 = (v) => Math.round((v || 0) * 100) / 100;
        const lines = [head.map(esc).join(",")];
        for (const r of this.filteredRows) {
            lines.push([r.name, r.salesperson ? r.salesperson[1] : "", r.policy ? r.policy[1] : "", r2(r.limit), r2(r.exposure),
                r2(r.receivable), r2(r.uninvoiced), r2(r.unallocated), r2(r.available), r2(r.usage), r2(r.overdue), r.oldest,
                ...AGEING.map((b) => r2(r.ageing[b.key])), ACCOUNT_STATUS[r.status]?.label || r.status].map(esc).join(","));
        }
        const blob = new Blob(["\ufeff" + lines.join("\n")], { type: "text/csv;charset=utf-8" });
        const url = URL.createObjectURL(blob);
        const link = document.createElement("a");
        link.href = url;
        link.download = `credit_files_${this.state.data.today.toISODate()}.csv`;
        document.body.appendChild(link);
        link.click();
        link.remove();
        URL.revokeObjectURL(url);
    }
}

registry.category("actions").add("prisma_credit_dashboard", PrismaCreditDashboard);
