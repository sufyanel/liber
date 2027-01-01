import { _t } from "@web/core/l10n/translation";
import { edition, lf } from "../core/edition";

const { DateTime } = luxon;

export const STATUS = {
    out: { label: _t("Out of stock"), color: "#EA6175", tone: "danger" },
    critical: { label: _t("Critical"), color: "#F08A5D", tone: "danger" },
    reorder: { label: _t("Below reorder point"), color: "#F4A261", tone: "warning" },
    soon: { label: _t("Running out soon"), color: "#FFD86D", tone: "warning" },
    ok: { label: _t("Covered"), color: "#43C5B1", tone: "success" },
    overstock: { label: _t("Overstock"), color: "#4EA7F2", tone: "info" },
    dead: { label: _t("Dead stock"), color: "#8481DD", tone: "muted" },
    nodemand: { label: _t("No demand"), color: "#C8CDD3", tone: "muted" },
};
export const RISK = ["out", "critical", "reorder"];

const SUMS = [
    "on_hand", "reserved", "free_qty", "incoming", "outgoing", "forecast", "stock_value",
    "sales_value", "suggested_value", "excess_value", "yearly_value", "consumption_value",
    "late_in", "late_out", "demand_30",
];

/**
 * Monday of the week a read_group week bucket belongs to. Odoo gives the first
 * day of the week in the user's language (Sunday or Monday), as a date or as a
 * UTC datetime; three days later always falls in the same Monday week.
 */
function weekKey(range) {
    const raw = range[0];
    const start = raw.length > 10
        ? DateTime.fromSQL(raw, { zone: "utc" }).setZone("default")
        : DateTime.fromISO(raw);
    return start.plus({ days: 3 }).startOf("week").toISODate();
}

function agg(group, name, op = "sum") {
    return group[`${lf(name)}:${op}`] || 0;
}

function m2o(group, name) {
    return group[lf(name)] || false;
}

/**
 * Domain on the planning lines for the current filters. Lines without a
 * warehouse add up all warehouses of their company; they are used when no
 * warehouse or every warehouse is selected.
 */
export function lineDomain(filters, warehouses, companyIds) {
    const domain = [[lf("company_id"), "in", companyIds]];
    const chosen = filters.warehouseIds.filter((id) => warehouses.some((w) => w.id === id));
    if (!chosen.length || chosen.length === warehouses.length) {
        domain.push([lf("warehouse_id"), "=", false]);
    } else {
        domain.push([lf("warehouse_id"), "in", chosen]);
    }
    if (filters.categoryId) {
        domain.push([lf("categ_id"), "child_of", filters.categoryId]);
    }
    if (filters.vendorId) {
        domain.push([lf("vendor_id"), "=", filters.vendorId]);
    }
    if (filters.abc) {
        domain.push([lf("abc"), "=", filters.abc]);
    }
    return domain;
}

/** View locations of the selected warehouses, for queries on moves and transfers. */
export function selectedWarehouses(filters, warehouses) {
    const chosen = warehouses.filter((w) => filters.warehouseIds.includes(w.id));
    return chosen.length ? chosen : warehouses;
}

const LIST_FIELDS = ["product_id", "warehouse_id", "status", "on_hand", "forecast", "daily_demand",
    "days_cover", "stockout_date", "suggested_qty", "suggested_value", "stock_value",
    "excess_value", "idle_days", "last_out_date", "abc_xyz", "vendor_id"];

function normalizeLine(row) {
    const out = { id: row.id };
    for (const name of LIST_FIELDS) {
        out[name] = row[lf(name)];
    }
    return out;
}

/**
 * Everything the dashboard shows, read as grouped totals so the amount of
 * products does not matter.
 */
export async function loadDashboard(orm, { filters, warehouses, companyIds, historyDays }) {
    const L = edition.lineModel;
    const domain = lineDomain(filters, warehouses, companyIds);
    const multi = domain.some((d) => d[0] === lf("warehouse_id") && d[1] === "in");
    const productCount = multi ? `${lf("product_id")}:count_distinct` : "__count";
    const sumAggs = SUMS.map((f) => `${lf(f)}:sum`);
    const today = DateTime.now().startOf("day");
    const horizon = today.plus({ weeks: 12 }).toISODate();
    const chosen = selectedWarehouses(filters, warehouses);
    const views = chosen.map((w) => w.view_location_id[0]);
    const typeIds = chosen.map((w) => w.id);
    const since = today.minus({ days: Math.max(historyDays, 84) - 1 }).startOf("week");
    const now = DateTime.now().toUTC().toFormat("yyyy-MM-dd HH:mm:ss");
    const lateDomain = (code) => [
        ["picking_type_code", "=", code],
        ["state", "in", ["waiting", "confirmed", "assigned"]],
        ["scheduled_date", "<", now],
        ["picking_type_id.warehouse_id", "in", typeIds],
    ];
    const top = (extra, order, limit = 8) =>
        orm.searchRead(L, [...domain, ...extra], LIST_FIELDS.map(lf), { order, limit });
    const snapshotDomain = [[lf("company_id"), "in", companyIds]];
    if (multi) {
        snapshotDomain.push([lf("warehouse_id"), "in", chosen.map((w) => w.id)]);
    } else {
        snapshotDomain.push([lf("warehouse_id"), "=", false]);
    }

    const [
        totals, byStatus, matrix, categories, vendors, byWarehouse, toOrder, runningOut,
        overstock, dead, shortages, snapshots, demand, lateReceipts, lateReceiptCount,
        lateDeliveryCount, noRule, toOrderCount, excessCount, byCompany,
    ] = await Promise.all([
        orm.formattedReadGroup(L, domain, [], [...sumAggs, productCount]),
        orm.formattedReadGroup(L, domain, [lf("status")], [productCount, `${lf("stock_value")}:sum`,
            `${lf("suggested_value")}:sum`, `${lf("excess_value")}:sum`]),
        orm.formattedReadGroup(L, [...domain, "|", [lf("on_hand"), ">", 0], [lf("demand_qty"), ">", 0]],
            [lf("abc"), lf("xyz")], [productCount, `${lf("stock_value")}:sum`]),
        orm.formattedReadGroup(L, domain, [lf("categ_id")], [productCount,
            `${lf("stock_value")}:sum`, `${lf("suggested_value")}:sum`, `${lf("yearly_value")}:sum`,
            `${lf("excess_value")}:sum`], { order: `${lf("stock_value")}:sum desc`, limit: 8 }),
        orm.formattedReadGroup(L, [...domain, [lf("suggested_qty"), ">", 0], [lf("vendor_id"), "!=", false]],
            [lf("vendor_id")], [productCount, `${lf("suggested_value")}:sum`],
            { order: `${lf("suggested_value")}:sum desc`, limit: 8 }),
        orm.formattedReadGroup(L, [[lf("company_id"), "in", companyIds], [lf("warehouse_id"), "in", chosen.map((w) => w.id)],
            ...domain.filter((d) => ![lf("company_id"), lf("warehouse_id")].includes(d[0]))],
        [lf("warehouse_id"), lf("status")], ["__count", `${lf("stock_value")}:sum`, `${lf("suggested_value")}:sum`]),
        top([[lf("suggested_qty"), ">", 0]], `${lf("suggested_value")} desc`),
        top([[lf("stockout_date"), "!=", false], [lf("daily_demand"), ">", 0]], `${lf("stockout_date")} asc, ${lf("suggested_value")} desc`),
        top([[lf("excess_value"), ">", 0], [lf("status"), "!=", "dead"]], `${lf("excess_value")} desc`),
        top([[lf("status"), "=", "dead"]], `${lf("stock_value")} desc`),
        orm.formattedReadGroup(L, [...domain, [lf("stockout_date"), "!=", false], [lf("stockout_date"), "<", horizon]],
            [`${lf("stockout_date")}:week`], [productCount]),
        orm.searchRead(edition.snapshotModel, snapshotDomain, [lf("data"), lf("refreshed_on"), lf("warehouse_id"), lf("duration")]),
        orm.formattedReadGroup("stock.move", [
            ["state", "=", "done"], ["date", ">=", since.toUTC().toFormat("yyyy-MM-dd HH:mm:ss")],
            ["location_id", "child_of", views], ["location_dest_id.usage", "in", ["customer", "production"]],
            ["product_id.is_storable", "=", true],
        ], ["date:week"], ["product_qty:sum", "__count"]),
        orm.searchRead("stock.picking", lateDomain("incoming"),
            ["name", "partner_id", "scheduled_date", "origin"], { order: "scheduled_date asc", limit: 8 }),
        orm.searchCount("stock.picking", lateDomain("incoming")),
        orm.searchCount("stock.picking", lateDomain("outgoing")),
        orm.formattedReadGroup(L, [...domain, [lf("has_rule"), "=", false], [lf("daily_demand"), ">", 0]], [], [productCount]),
        orm.formattedReadGroup(L, [...domain, [lf("suggested_qty"), ">", 0]], [], [productCount]),
        orm.formattedReadGroup(L, [...domain, [lf("excess_value"), ">", 0], [lf("status"), "!=", "dead"]], [], [productCount]),
        // a company with one warehouse keeps its company lines only
        orm.formattedReadGroup(L, [[lf("company_id"), "in", companyIds], [lf("warehouse_id"), "=", false],
            ...domain.filter((d) => ![lf("company_id"), lf("warehouse_id")].includes(d[0]))],
        [lf("company_id"), lf("status")], ["__count", `${lf("stock_value")}:sum`, `${lf("suggested_value")}:sum`]),
    ]);

    const total = totals[0] || {};
    const products = total[productCount] || 0;
    const statusRows = Object.keys(STATUS).map((key) => {
        const g = byStatus.find((r) => r[lf("status")] === key) || {};
        return {
            key,
            ...STATUS[key],
            count: g[productCount] || 0,
            value: agg(g, "stock_value"),
            toOrder: agg(g, "suggested_value"),
            excess: agg(g, "excess_value"),
        };
    });
    const count = (key) => statusRows.find((r) => r.key === key).count;
    const cells = {};
    for (const g of matrix) {
        cells[`${g[lf("abc")] || "C"}${g[lf("xyz")] || "Z"}`] = {
            count: g[productCount] || 0,
            value: agg(g, "stock_value"),
        };
    }
    const warehouseRows = chosen.map((wh) => {
        let rows = byWarehouse.filter((g) => m2o(g, "warehouse_id")?.[0] === wh.id);
        const companyId = wh.company_id[0];
        if (!rows.length && warehouses.filter((w) => w.company_id[0] === companyId).length === 1) {
            rows = byCompany.filter((g) => m2o(g, "company_id")?.[0] === companyId);
        }
        const sumOf = (name) => rows.reduce((t, g) => t + agg(g, name), 0);
        const countOf = (keys) => rows.filter((g) => keys.includes(g[lf("status")]))
            .reduce((t, g) => t + g.__count, 0);
        return {
            id: wh.id,
            name: wh.name,
            products: rows.reduce((t, g) => t + g.__count, 0),
            value: sumOf("stock_value"),
            toOrder: sumOf("suggested_value"),
            atRisk: countOf(RISK),
            out: countOf(["out"]),
        };
    });

    // planned stock value per week: add up the snapshots of the selected scope
    const weeks = [];
    let refreshedOn = false;
    for (const snap of snapshots) {
        const stamp = snap[lf("refreshed_on")];
        if (stamp && (!refreshedOn || stamp < refreshedOn)) {
            refreshedOn = stamp;
        }
        let data = [];
        try {
            data = JSON.parse(snap[lf("data")] || "[]");
        } catch {
            data = [];
        }
        data.forEach((w, i) => {
            const week = weeks[i] || (weeks[i] = { start: w.start, value: 0, inValue: 0, outValue: 0 });
            week.value += w.value || 0;
            week.inValue += w.in_value || 0;
            week.outValue += w.out_value || 0;
        });
    }
    const shortageWeeks = [];
    for (let w = today.startOf("week"), i = 0; i < 12; i++, w = w.plus({ weeks: 1 })) {
        shortageWeeks.push({ start: w, key: w.toISODate(), count: 0 });
    }
    for (const g of shortages) {
        const range = g[`${lf("stockout_date")}:week`];
        if (!range) {
            continue;
        }
        const start = weekKey(range);
        const week = shortageWeeks.find((w) => w.key === start) ||
            (start < shortageWeeks[0].key ? shortageWeeks[0] : null);
        if (week) {
            week.count += g[productCount] || 0;
        }
    }
    const demandWeeks = [];
    for (let w = since; w <= today; w = w.plus({ weeks: 1 })) {
        demandWeeks.push({ start: w, key: w.toISODate(), qty: 0, moves: 0 });
    }
    for (const g of demand) {
        const range = g["date:week"];
        if (!range) {
            continue;
        }
        const start = weekKey(range);
        const week = demandWeeks.find((w) => w.key === start);
        if (week) {
            week.qty += g["product_qty:sum"] || 0;
            week.moves += g.__count || 0;
        }
    }
    const stockValue = agg(total, "stock_value");
    const yearly = agg(total, "yearly_value");
    const turnover = stockValue > 0 ? yearly / stockValue : 0;
    const withDemand = statusRows.filter((r) => !["dead", "nodemand"].includes(r.key))
        .reduce((t, r) => t + r.count, 0);

    return {
        domain,
        multi,
        productCount: products,
        stockValue,
        salesValue: agg(total, "sales_value"),
        onHand: agg(total, "on_hand"),
        incoming: agg(total, "incoming"),
        outgoing: agg(total, "outgoing"),
        toOrderValue: agg(total, "suggested_value"),
        toOrderCount: toOrderCount[0]?.[productCount] || 0,
        excessValue: statusRows.filter((r) => r.key !== "dead").reduce((t, r) => t + r.excess, 0),
        overstockCount: excessCount[0]?.[productCount] || 0,
        deadValue: statusRows.find((r) => r.key === "dead").value,
        deadCount: count("dead"),
        out: count("out"),
        critical: count("critical"),
        reorder: count("reorder"),
        soon: count("soon"),
        covered: count("ok"),
        withDemand,
        lateIn: agg(total, "late_in"),
        lateOut: agg(total, "late_out"),
        lateReceiptCount,
        lateDeliveryCount,
        noRule: noRule[0]?.[productCount] || 0,
        turnover,
        daysOfInventory: turnover > 0 ? 365 / turnover : 0,
        yearlyValue: yearly,
        statusRows,
        cells,
        categories: categories.map((g) => ({
            id: m2o(g, "categ_id")?.[0] || false,
            name: m2o(g, "categ_id")?.[1] || _t("No category"),
            count: g[productCount] || 0,
            value: agg(g, "stock_value"),
            toOrder: agg(g, "suggested_value"),
            turnover: agg(g, "stock_value") > 0 ? agg(g, "yearly_value") / agg(g, "stock_value") : 0,
        })),
        vendors: vendors.map((g) => ({
            id: m2o(g, "vendor_id")?.[0],
            name: m2o(g, "vendor_id")?.[1] || "",
            count: g[productCount] || 0,
            value: agg(g, "suggested_value"),
        })),
        warehouseRows,
        toOrder: toOrder.map(normalizeLine),
        runningOut: runningOut.map(normalizeLine),
        overstock: overstock.map(normalizeLine),
        dead: dead.map(normalizeLine),
        weeks,
        shortageWeeks,
        demandWeeks,
        lateReceipts,
        refreshedOn: refreshedOn ? DateTime.fromSQL(refreshedOn, { zone: "utc" }).setZone("default") : null,
        hasSnapshot: snapshots.length > 0,
        today,
    };
}
