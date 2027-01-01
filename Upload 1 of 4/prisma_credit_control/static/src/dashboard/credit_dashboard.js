import { _t } from "@web/core/l10n/translation";
import { registry } from "@web/core/registry";
import { loadBundle } from "@web/core/assets";
import { user } from "@web/core/user";
import { useService } from "@web/core/utils/hooks";
import { useChart } from "@web/core/utils/chart_hook";
import { formatDate, formatDateTime } from "@web/core/l10n/dates";
import { formatFloat, formatMonetary } from "@web/views/fields/formatters";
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

const CHECKPOINTS = {
    sale: _t("Quotation confirmation"),
    invoice: _t("Invoice posting"),
    delivery: _t("Delivery validation"),
    pos: _t("Point of Sale"),
    website: _t("Website checkout"),
    manual: _t("Manual check"),
};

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
    limited: { label: _t("With a limit"), test: (a) => a.limit > 0 },
    extension: { label: _t("With a temporary increase"), test: (a) => a.extension > 0 },
    exempt: { label: _t("Exempt from checks"), test: (a) => a.exempt },
    duesoon: { label: _t("Invoices due in 30 days"), test: (a) => a.dueSoon > 0 },
    ordered: { label: _t("Orders not invoiced"), test: (a) => a.uninvoiced > 0 },
    reviewsoon: { label: _t("Review in the next 30 days"),
        test: (a, today) => a.nextReview && a.nextReview > today && a.nextReview <= today.plus({ days: 30 }) },
};

const COLUMNS = [
    { key: "name", label: _t("Customer"), sort: (a) => a.name.toLowerCase(), align: "start" },
    { key: "salesperson", label: _t("Salesperson"), sort: (a) => (a.salesperson ? a.salesperson[1] : ""), align: "start" },
    { key: "limit", label: _t("Limit in use"), sort: (a) => a.limit },
    { key: "receivable", label: _t("Open invoices"), sort: (a) => a.receivable },
    { key: "uninvoiced", label: _t("Orders"), sort: (a) => a.uninvoiced },
    { key: "unallocated", label: _t("Unallocated"), sort: (a) => a.unallocated },
    { key: "exposure", label: _t("Exposure"), sort: (a) => a.exposure },
    { key: "available", label: _t("Available"), sort: (a) => a.available },
    { key: "usage", label: _t("Used"), sort: (a) => a.usage },
    { key: "overdue", label: _t("Overdue"), sort: (a) => a.overdue },
    { key: "oldest", label: _t("Days late"), sort: (a) => a.oldest },
    { key: "review", label: _t("Next review"), sort: (a) => (a.nextReview ? a.nextReview.toISODate() : "9999"), align: "start" },
    { key: "status", label: _t("Status"), sort: (a) => ACCOUNT_STATUS[a.status]?.order || 9, align: "start" },
];

function textColor() {
    const v = getComputedStyle(document.documentElement).getPropertyValue("--o-main-text-color");
    return (v && v.trim()) || "#555759";
}

// colours of Odoo's own dashboards
const BLUE = "#4EA7F2";
const RED = "#EA6175";
const GREEN = "#43C5B1";
const ORANGE = "#F4A261";
const YELLOW = "#FFD86D";
const PURPLE = "#8481DD";
const GREY = "#C8CDD3";

/** Chart card body in the style of the Dashboards app. */
class CreditChart extends Component {
    static template = "prisma_credit_control.CreditChart";
    props = useProps({
        type: t.string(),
        labels: t.array(),
        datasets: t.array(),
        format: t.function().optional(),
        onSelect: t.function().optional(),
        stacked: t.boolean().optional(false),
        horizontal: t.boolean().optional(false),
        legend: t.boolean().optional(false),
        height: t.number().optional(280),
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
                    this.props.onSelect(elements[0].index, elements[0].datasetIndex);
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
                        label: (c) => `${c.dataset.label || c.label}: ${format(round ? c.parsed : c.parsed[valueAxis])}`,
                    },
                },
            },
        };
        if (round) {
            options.cutout = "62%";
        } else {
            options.scales = {
                [indexAxis]: { stacked: this.props.stacked, grid: { display: false },
                    ticks: { color, maxRotation: 0, autoSkipPadding: 10 } },
                [valueAxis]: { stacked: this.props.stacked, beginAtZero: true, border: { display: false },
                    grid: { color: "rgba(0, 0, 0, 0.06)" }, ticks: { color, callback: (v) => format(v), maxTicksLimit: 6 } },
            };
        }
        return { type: this.props.type, data: { labels: this.props.labels, datasets: this.props.datasets }, options };
    }
}

class CreditScore extends Component {
    static template = "prisma_credit_control.Score";
    props = useProps({
        title: t.string(),
        value: t.any(),
        base: t.any().optional(""),
        tone: t.string().optional(""),
        click: t.function().optional(),
    });
}

export class PrismaCreditDashboard extends Component {
    static template = "prisma_credit_control.CreditDashboard";
    static components = { Dropdown, CreditChart, Score: CreditScore };

    props = useProps(standardActionServiceProps);

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.notification = useService("notification");
        this.STATUS = ACCOUNT_STATUS;
        this.COLUMNS = COLUMNS;
        this.OUTCOMES = OUTCOMES;
        this.CHECKPOINTS = CHECKPOINTS;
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
            // the charts are child components; Chart.js has to be loaded first
            const [isAdmin] = await Promise.all([user.hasGroup("base.group_system"), loadBundle("web.chartjs_lib")]);
            this.isAdmin = isAdmin;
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
        const since90 = DateTime.now().minus({ days: 89 }).startOf("day").toISODate();
        const since30 = since.toISODate();
        const in30 = DateTime.now().plus({ days: 30 }).toISODate();
        const todayIso = DateTime.now().toISODate();
        const safe = (promise) => promise.catch(() => null);
        const [companyRec, accounts, requests, events, extensionRows, policies, decided, invoiced, collected, dueSoon] = await Promise.all([
            this.orm.read("res.company", [company], ["name", "currency_id"]),
            this.orm.searchRead(E.model("account"), [[f("company_id"), "=", company], [f("active"), "=", true]], accountFields, { limit: 10000 }),
            this.orm.searchRead(E.model("request"), [[f("company_id"), "=", company], [f("state"), "=", "pending"]],
                [f("name"), f("partner_id"), f("account_id"), f("amount"), f("excess"), f("request_type"), f("document_name"),
                    f("sale_order_id"), "create_date", f("can_decide")], { order: "create_date desc", limit: 500 }),
            this.orm.searchRead(E.model("event"), [[f("company_id"), "=", company], ["create_date", ">=", sinceStr]],
                [f("partner_id"), f("account_id"), f("outcome"), f("amount"), f("document_name"), f("checkpoint"), f("res_model"), f("res_id"), "create_date"],
                { order: "create_date desc", limit: 5000 }),
            this.orm.searchRead(E.model("extension"), [[f("company_id"), "=", company], [f("state"), "=", "approved"]],
                [f("account_id"), f("amount"), f("date_end")], { limit: 5000 }),
            this.orm.searchRead(E.model("policy"), [[f("company_id"), "=", company]], [E.field("name")]),
            this.orm.searchRead(E.model("request"), [[f("company_id"), "=", company], [f("state"), "in", ["approved", "refused"]],
                [f("decided_on"), ">=", sinceStr]], [f("account_id"), f("state"), f("amount"), f("decided_on"), "create_date"],
            { limit: 5000 }),
            safe(this.orm.formattedReadGroup("account.move", [["company_id", "=", company], ["state", "=", "posted"],
                ["move_type", "in", ["out_invoice", "out_refund"]], ["invoice_date", ">=", since90]],
            ["commercial_partner_id"], ["amount_total_signed:sum", "__count"])),
            safe(this.orm.formattedReadGroup("account.payment", [["company_id", "=", company], ["partner_type", "=", "customer"],
                ["payment_type", "=", "inbound"], ["state", "in", ["in_process", "paid"]], ["date", ">=", since30]],
            ["partner_id"], ["amount_company_currency_signed:sum", "__count"])),
            safe(this.orm.formattedReadGroup("account.move", [["company_id", "=", company], ["state", "=", "posted"],
                ["move_type", "=", "out_invoice"], ["payment_state", "in", ["not_paid", "partial"]],
                ["invoice_date_due", ">=", todayIso], ["invoice_date_due", "<=", in30]],
            ["commercial_partner_id"], ["amount_residual_signed:sum", "__count"])),
        ]);
        const byPartner = (groups, field, amountKey) => {
            const map = {};
            for (const g of groups || []) {
                if (g[field]) {
                    map[g[field][0]] = { amount: g[amountKey] || 0, count: g.__count || 0 };
                }
            }
            return map;
        };
        const invoicedBy = byPartner(invoiced, "commercial_partner_id", "amount_total_signed:sum");
        const collectedBy = byPartner(collected, "partner_id", "amount_company_currency_signed:sum");
        const dueBy = byPartner(dueSoon, "commercial_partner_id", "amount_residual_signed:sum");
        const extensionBy = {};
        for (const x of extensionRows) {
            const acc = x[f("account_id")];
            if (acc) {
                const entry = extensionBy[acc[0]] || (extensionBy[acc[0]] = { amount: 0, ending: null });
                entry.amount += x[f("amount")] || 0;
                const end = x[f("date_end")] ? DateTime.fromISO(x[f("date_end")]) : null;
                entry.ending = end && (!entry.ending || end < entry.ending) ? end : entry.ending;
            }
        }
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
            lastReview: null,
            invoiced90: invoicedBy[a[f("partner_id")]?.[0]]?.amount || 0,
            invoices90: invoicedBy[a[f("partner_id")]?.[0]]?.count || 0,
            collected30: collectedBy[a[f("partner_id")]?.[0]]?.amount || 0,
            payments30: collectedBy[a[f("partner_id")]?.[0]]?.count || 0,
            dueSoon: dueBy[a[f("partner_id")]?.[0]]?.amount || 0,
            dueSoonCount: dueBy[a[f("partner_id")]?.[0]]?.count || 0,
            extensionEnd: extensionBy[a.id]?.ending || null,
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
            extensions: extensionRows.length,
            accountingAccess: invoiced !== null && dueSoon !== null,
            paymentsAccess: collected !== null,
            decided: decided.map((r) => ({
                account: r[f("account_id")], state: r[f("state")], amount: r[f("amount")] || 0,
                hours: r[f("decided_on")] && r.create_date
                    ? DateTime.fromSQL(r[f("decided_on")], { zone: "utc" }).diff(DateTime.fromSQL(r.create_date, { zone: "utc" }), "hours").hours
                    : 0,
            })),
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

    /** Money for the score cards: large amounts in thousands or millions. */
    bigMoney(value) {
        const abs = Math.abs(value || 0);
        const currencyId = this.state.data?.currencyId;
        if (abs >= 1e7) {
            return formatMonetary(value / 1e6, { currencyId, digits: [16, 1] }) + "M";
        }
        if (abs >= 1e5) {
            return formatMonetary(value / 1e3, { currencyId, digits: [16, 0] }) + "k";
        }
        return formatMonetary(value || 0, { currencyId, digits: [16, 0] });
    }

    count(value) {
        return formatFloat(value || 0, { digits: [16, 0] });
    }

    bar(value, rows, field) {
        const max = Math.max(...rows.map((r) => Math.abs(r[field] || 0)), 0);
        const width = max ? Math.round((Math.abs(value || 0) / max) * 100) : 0;
        return `background: linear-gradient(to right, var(--pcd-bar) ${width}%, transparent ${width}%);`;
    }

    // ------------------------------------------------------------------
    // charts
    // ------------------------------------------------------------------

    get ageingChart() {
        const rows = this.ageing;
        return {
            labels: rows.map((b) => String(b.label)),
            datasets: [{ label: String(_t("Open invoices")), data: rows.map((b) => b.amount),
                backgroundColor: [GREEN, YELLOW, ORANGE, RED, "#B5475A"], borderRadius: 3, maxBarThickness: 56 }],
        };
    }

    get statusChart() {
        const colors = { hold: RED, over: "#F08A5D", overdue: ORANGE, warning: YELLOW, ok: GREEN, none: GREY };
        const rows = this.statusList;
        return {
            rows,
            labels: rows.map((s) => String(s.label)),
            datasets: [{ label: String(_t("Customers")), data: rows.map((s) => s.count),
                backgroundColor: rows.map((s) => colors[s.key]), borderWidth: 1 }],
        };
    }

    get checksChart() {
        const colors = { blocked: RED, held: ORANGE, warned: YELLOW, released: BLUE, passed: GREEN };
        const days = this.state.data.days;
        return {
            labels: days.map((d) => d.day.toFormat("dd LLL")),
            datasets: Object.entries(OUTCOMES).map(([key, info]) => ({
                label: String(info.label), data: days.map((d) => d[key] || 0), backgroundColor: colors[key],
            })),
        };
    }

    get exposureChart() {
        const list = this.topExposure.slice(0, 8);
        return {
            list,
            labels: list.map((a) => (a.name.length > 24 ? `${a.name.slice(0, 23)}…` : a.name)),
            datasets: [
                { label: String(_t("Exposure")), data: list.map((a) => a.exposure),
                    backgroundColor: list.map((a) => (a.limit && a.exposure > a.limit ? RED : BLUE)), borderRadius: 3 },
                { label: String(_t("Limit in use")), data: list.map((a) => a.limit), backgroundColor: "rgba(67, 197, 177, 0.55)", borderRadius: 3 },
            ],
        };
    }

    onAgeing = (index) => this.openAgeing(this.ageing[index].key);
    onStatus = (index) => this.openFocus(this.statusChart.rows[index].key === "none" ? "nolimit" : this.statusChart.rows[index].key, this.statusChart.rows[index].label);
    onChecks = (index, datasetIndex) => this.selectChecks(this.state.data.days[index], Object.keys(OUTCOMES)[datasetIndex]);
    onExposure = (index) => this.openAccount(this.exposureChart.list[index]);

    /** Open the standard list of credit files behind a figure. */
    openFocus(key, label) {
        const test = key in ACCOUNT_STATUS && !FOCUS[key]
            ? (a) => a.status === key
            : FOCUS[key].test;
        const ids = this.rows.filter((r) => test(r, this.state.data.today)).map((r) => r.id);
        return this.openAction(E.accountAction, [["id", "in", ids]], label || FOCUS[key]?.label);
    }

    openAgeing(key) {
        const ids = this.rows.filter((r) => r.ageing[key] > 0).map((r) => r.id);
        return this.openAction(E.accountAction, [["id", "in", ids]], AGEING.find((b) => b.key === key).label);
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
            limitedCount: limited.length,
            headroom: limited.reduce((t, r) => t + Math.max(r.available, 0), 0),
            excess: limited.reduce((t, r) => t + Math.max(r.exposure - r.limit, 0), 0),
            extensionAmount: sum("extension"),
            extensionCount: rows.filter((r) => r.extension > 0).length,
            extensionEnding: rows.filter((r) => r.extensionEnd && r.extensionEnd <= this.state.data.today.plus({ days: 7 })).length,
            exempt: rows.filter((r) => r.exempt).length,
            reviewSoon: rows.filter((r) => FOCUS.reviewsoon.test(r, this.state.data.today)).length,
            invoiced90: sum("invoiced90"),
            invoices90: sum("invoices90"),
            collected30: sum("collected30"),
            payments30: sum("payments30"),
            dueSoon: sum("dueSoon"),
            dueSoonCount: sum("dueSoonCount"),
            dueSoonCustomers: rows.filter((r) => r.dueSoon > 0).length,
            dso: sum("invoiced90") > 0 ? (sum("receivable") / sum("invoiced90")) * 90 : 0,
            overduePct: sum("receivable") > 0 ? (sum("overdue") / sum("receivable")) * 100 : 0,
            avgDaysLate: (() => {
                const late = rows.filter((r) => r.overdue > 0);
                const weight = late.reduce((t, r) => t + r.overdue, 0);
                return weight ? late.reduce((t, r) => t + r.oldest * r.overdue, 0) / weight : 0;
            })(),
            oldestLate: Math.max(0, ...rows.map((r) => r.oldest || 0)),
            ordered: rows.filter((r) => r.uninvoiced > 0).length,
            decided: this.state.data.decided.filter((r) => !r.account || ids.has(r.account[0])),
        };
    }

    get summary() {
        const t = this.totals;
        return [
            { key: "exposure", label: _t("Exposure"), value: this.money(t.exposure) },
            { key: "receivable", label: _t("Open invoices"), value: this.money(t.receivable) },
            { key: "ordered", label: _t("Orders not invoiced"), value: this.money(t.uninvoiced) },
            { key: "unallocated", label: _t("Unallocated payments"), value: this.money(t.unallocated) },
            { key: "overdue", label: _t("Overdue"), value: this.money(t.overdue), tone: t.overdue ? "danger" : "" },
            { key: "limited", label: _t("Limits in use"), value: this.money(t.limit) },
            { key: "usage", label: _t("Limits used"), value: this.pct(t.usage), tone: t.usage > 100 ? "danger" : "" },
            { key: "over", label: _t("Over limit"), value: t.over, tone: t.over ? "danger" : "" },
            { key: "hold", label: _t("On hold"), value: t.hold, tone: t.hold ? "danger" : "" },
            { key: "pending", label: _t("Waiting for approval"), value: t.pendingCount, tone: t.pendingCount ? "warning" : "" },
        ];
    }

    get bySalesperson() {
        return this.groupRows((r) => r.salesperson, _t("No salesperson"));
    }

    get byPolicy() {
        return this.groupRows((r) => r.policy, _t("No policy"));
    }

    groupRows(keyOf, emptyLabel) {
        const groups = new Map();
        for (const r of this.rows) {
            const k = keyOf(r);
            const id = k ? k[0] : 0;
            const g = groups.get(id) || { id, name: k ? k[1] : emptyLabel, customers: 0, exposure: 0, overdue: 0, over: 0, limit: 0 };
            g.customers += 1;
            g.exposure += r.exposure;
            g.overdue += r.overdue;
            g.limit += r.limit;
            g.over += r.status === "over" ? 1 : 0;
            groups.set(id, g);
        }
        return [...groups.values()].sort((a, b) => b.exposure - a.exposure);
    }

    get outcomeRows() {
        const events = this.totals.events;
        return Object.entries(OUTCOMES).map(([key, info]) => {
            const list = events.filter((e) => e.outcome === key);
            return { key, ...info, count: list.length, amount: list.reduce((t, e) => t + e.amount, 0) };
        });
    }

    get checkpointRows() {
        const events = this.totals.events;
        return Object.entries(CHECKPOINTS).map(([key, label]) => {
            const list = events.filter((e) => e.checkpoint === key);
            return {
                key, label, count: list.length,
                stopped: list.filter((e) => ["held", "blocked"].includes(e.outcome)).length,
                amount: list.reduce((t, e) => t + e.amount, 0),
            };
        }).filter((r) => r.count);
    }

    get approvalInfo() {
        const decided = this.totals.decided;
        const approved = decided.filter((r) => r.state === "approved");
        const refused = decided.filter((r) => r.state === "refused");
        const hours = decided.filter((r) => r.hours > 0);
        return {
            approved: approved.length,
            approvedAmount: approved.reduce((t, r) => t + r.amount, 0),
            refused: refused.length,
            refusedAmount: refused.reduce((t, r) => t + r.amount, 0),
            avgHours: hours.length ? hours.reduce((t, r) => t + r.hours, 0) / hours.length : 0,
        };
    }

    get ageingRows() {
        const total = this.ageing.reduce((t, b) => t + b.amount, 0);
        return this.ageing.map((b) => ({
            ...b,
            customers: this.rows.filter((r) => r.ageing[b.key] > 0).length,
            pct: total ? (b.amount / total) * 100 : 0,
        }));
    }

    hours(value) {
        if (!value) {
            return _t("None decided");
        }
        if (value < 1) {
            return _t("Under an hour");
        }
        if (value < 48) {
            return _t("%s hours", formatFloat(value, { digits: [16, 0] }));
        }
        return _t("%s days", formatFloat(value / 24, { digits: [16, 1] }));
    }

    days(value) {
        return _t("%s days", formatFloat(value || 0, { digits: [16, 0] }));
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
            case "review":
                return row.nextReview ? this.day(row.nextReview) : "";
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

    onSummary(key) {
        if (key === "pending") {
            return this.openPending();
        }
        const map = { receivable: "exposure", usage: "limited", unallocated: "unallocated" };
        this.setFocus(map[key] || key);
    }

    openExtensions() {
        return this.openAction(E.extensionAction, [[E.field("state"), "=", "approved"]]);
    }

    openDecided(state) {
        const since = this.state.data.today.minus({ days: 29 }).toUTC().toFormat("yyyy-MM-dd HH:mm:ss");
        return this.openAction(E.requestAction, [[E.field("state"), "=", state], [E.field("decided_on"), ">=", since]]);
    }

    openCheckpoint(key) {
        const since = this.state.data.today.minus({ days: 29 }).toUTC().toFormat("yyyy-MM-dd HH:mm:ss");
        return this.openAction(E.eventAction, [[E.field("checkpoint"), "=", key], ["create_date", ">=", since]]);
    }

    partnerIds() {
        return this.rows.map((r) => r.partner?.[0]).filter(Boolean);
    }

    openInvoices(kind) {
        const company = user.activeCompany.id;
        const base = [["company_id", "=", company], ["state", "=", "posted"], ["commercial_partner_id", "in", this.partnerIds()]];
        const today = this.state.data.today;
        const domains = {
            open: [...base, ["move_type", "=", "out_invoice"], ["payment_state", "in", ["not_paid", "partial"]]],
            overdue: [...base, ["move_type", "=", "out_invoice"], ["payment_state", "in", ["not_paid", "partial"]],
                ["invoice_date_due", "<", today.toISODate()]],
            duesoon: [...base, ["move_type", "=", "out_invoice"], ["payment_state", "in", ["not_paid", "partial"]],
                ["invoice_date_due", ">=", today.toISODate()], ["invoice_date_due", "<=", today.plus({ days: 30 }).toISODate()]],
            invoiced: [...base, ["move_type", "in", ["out_invoice", "out_refund"]],
                ["invoice_date", ">=", today.minus({ days: 89 }).toISODate()]],
        };
        const names = { open: _t("Open invoices"), overdue: _t("Overdue invoices"), duesoon: _t("Due in 30 days"), invoiced: _t("Invoiced, last 90 days") };
        return this.action.doAction({
            type: "ir.actions.act_window", name: names[kind], res_model: "account.move",
            views: [[false, "list"], [false, "form"]], domain: domains[kind],
            context: { default_move_type: "out_invoice", create: false },
        });
    }

    openPayments() {
        const since = this.state.data.today.minus({ days: 29 }).toISODate();
        return this.action.doAction({
            type: "ir.actions.act_window", name: _t("Customer payments, last 30 days"), res_model: "account.payment",
            views: [[false, "list"], [false, "form"]],
            domain: [["company_id", "=", user.activeCompany.id], ["partner_type", "=", "customer"], ["payment_type", "=", "inbound"],
                ["state", "in", ["in_process", "paid"]], ["date", ">=", since], ["partner_id", "in", this.partnerIds()]],
            context: { create: false },
        });
    }

    selectSalesperson(row) {
        this.setSalesperson(this.state.salespersonId === row.id ? 0 : row.id);
    }

    selectPolicy(row) {
        this.setPolicy(this.state.policyId === row.id ? 0 : row.id);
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
        const domain = [["create_date", ">=", since]];
        if (outcomes) {
            domain.push([E.field("outcome"), "in", outcomes]);
        }
        return this.openAction(E.eventAction, domain);
    }

    async openEvent(event) {
        // the document may belong to another salesperson: then show the check itself
        const readable = event.resModel && event.resId && await this.orm
            .searchCount(event.resModel, [["id", "=", event.resId]]).catch(() => 0);
        if (readable) {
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
