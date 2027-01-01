import { _t } from "@web/core/l10n/translation";
import { pf } from "../core/edition";

const { DateTime } = luxon;

export const MAX_PRODUCTS = 5000;

const PLANNING_FIELDS = {
    serviceLevel: ["forecast_service_level", 95],
    defaultLead: ["forecast_default_lead", 7],
    orderCost: ["forecast_order_cost", 50],
    holdingRate: ["forecast_holding_rate", 25],
    deadDays: ["forecast_dead_days", 90],
    abcA: ["forecast_abc_a", 80],
    abcB: ["forecast_abc_b", 95],
    xyzX: ["forecast_xyz_x", 0.5],
    xyzY: ["forecast_xyz_y", 1.0],
};

export const STATUS = {
    out: { label: _t("Out of stock"), tone: "danger", order: 1 },
    critical: { label: _t("Critical"), tone: "danger", order: 2 },
    reorder: { label: _t("Below reorder point"), tone: "warning", order: 3 },
    soon: { label: _t("Running out soon"), tone: "warning", order: 4 },
    ok: { label: _t("Covered"), tone: "success", order: 5 },
    overstock: { label: _t("Overstock"), tone: "info", order: 6 },
    dead: { label: _t("Dead stock"), tone: "secondary", order: 7 },
    nodemand: { label: _t("No demand"), tone: "muted", order: 8 },
};

/** Standard normal quantile (Acklam's approximation), for the service level factor. */
export function zScore(percent) {
    const p = Math.min(Math.max(percent / 100, 0.5), 0.9999);
    const a = [-39.6968302866538, 220.946098424521, -275.928510446969, 138.357751867269, -30.6647980661472, 2.50662827745924];
    const b = [-54.4760987982241, 161.585836858041, -155.698979859887, 66.8013118877197, -13.2806815528857];
    const c = [-0.00778489400243029, -0.322396458041136, -2.40075827716184, -2.54973253934373, 4.37466414146497, 2.93816398269878];
    const d = [0.00778469570904146, 0.32246712907004, 2.445134137143, 3.75440866190742];
    const plow = 0.02425;
    if (p > 1 - plow) {
        const q = Math.sqrt(-2 * Math.log(1 - p));
        return -(((((c[0] * q + c[1]) * q + c[2]) * q + c[3]) * q + c[4]) * q + c[5]) /
            ((((d[0] * q + d[1]) * q + d[2]) * q + d[3]) * q + 1);
    }
    const q = p - 0.5;
    const r = q * q;
    return (((((a[0] * r + a[1]) * r + a[2]) * r + a[3]) * r + a[4]) * r + a[5]) * q /
        (((((b[0] * r + b[1]) * r + b[2]) * r + b[3]) * r + b[4]) * r + 1);
}

export async function loadPlanningSettings(orm, companyId) {
    const names = Object.values(PLANNING_FIELDS).map(([name]) => pf(name));
    const settings = {};
    let record = {};
    try {
        [record] = await orm.read("res.company", [companyId], names);
    } catch {
        record = {};
    }
    for (const [key, [name, fallback]] of Object.entries(PLANNING_FIELDS)) {
        const value = record?.[pf(name)];
        settings[key] = value || value === 0 ? value : fallback;
    }
    if (!settings.serviceLevel) {
        settings.serviceLevel = 95;
    }
    return settings;
}

function toDay(value) {
    return value ? DateTime.fromSQL(value, { zone: "utc" }).setZone("default").startOf("day") : null;
}

function locationDomain(field, warehouses) {
    if (!warehouses || !warehouses.length) {
        return [[`${field}.warehouse_id`, "!=", false]];
    }
    return [[field, "child_of", warehouses.map((w) => w.view_location_id[0])]];
}

function outsideDomain(field, warehouses) {
    if (!warehouses || !warehouses.length) {
        return [[`${field}.warehouse_id`, "=", false]];
    }
    return ["!", [field, "child_of", warehouses.map((w) => w.view_location_id[0])]];
}

/**
 * Read everything the dashboard needs in a handful of grouped queries.
 */
export async function loadDashboardData(orm, { warehouses, categoryId, historyDays, includeDraft, context }) {
    const ctx = { ...context };
    const warehouse = warehouses && warehouses.length ? warehouses : null;
    if (warehouse) {
        ctx.warehouse_id = warehouse.length === 1 ? warehouse[0].id : warehouse.map((w) => w.id);
    }
    const productDomain = [["is_storable", "=", true]];
    if (categoryId) {
        productDomain.push(["categ_id", "child_of", categoryId]);
    }
    const products = await orm.searchRead("product.product", productDomain, [
        "display_name", "default_code", "categ_id", "standard_price", "uom_id", "product_tmpl_id",
        "qty_available", "free_qty", "virtual_available", "incoming_qty", "outgoing_qty",
    ], { context: ctx, limit: MAX_PRODUCTS, order: "default_code, id" });
    const ids = products.map((p) => p.id);
    if (!ids.length) {
        return { products, ids };
    }
    const today = DateTime.now().startOf("day");
    const since = today.minus({ days: historyDays - 1 }).toUTC().toFormat("yyyy-MM-dd HH:mm:ss");
    const states = ["waiting", "confirmed", "partially_available", "assigned"];
    if (includeDraft) {
        states.push("draft");
    }
    const inWh = (f) => locationDomain(f, warehouse);
    const outWh = (f) => outsideDomain(f, warehouse);
    const done = [["product_id", "in", ids], ["state", "=", "done"]];
    const shippedDomain = [...done, ["date", ">=", since], ...inWh("location_id"),
        ["location_dest_id.usage", "in", ["customer", "production"]]];
    const returnedDomain = [...done, ["date", ">=", since], ...inWh("location_dest_id"),
        ["location_id.usage", "=", "customer"]];
    const planned = [["product_id", "in", ids], ["state", "in", states]];
    const moveFields = ["product_id", "date", "product_qty", "picking_id", "partner_id", "reference"];

    const [weekly, returned, lastOut, incoming, outgoing, rules, sellers] = await Promise.all([
        orm.formattedReadGroup("stock.move", shippedDomain, ["product_id", "date:week"], ["product_qty:sum"], { context: ctx }),
        orm.formattedReadGroup("stock.move", returnedDomain, ["product_id"], ["product_qty:sum"], { context: ctx }),
        orm.formattedReadGroup("stock.move", [...done, ...inWh("location_id"),
            ["location_dest_id.usage", "in", ["customer", "production"]]], ["product_id"], ["date:max"], { context: ctx }),
        orm.searchRead("stock.move", [...planned, ...inWh("location_dest_id"), ...outWh("location_id")],
            moveFields, { context: ctx, limit: 20000, order: "date, id" }),
        orm.searchRead("stock.move", [...planned, ...inWh("location_id"), ...outWh("location_dest_id")],
            moveFields, { context: ctx, limit: 20000, order: "date, id" }),
        orm.searchRead("stock.warehouse.orderpoint", [["product_id", "in", ids],
            ...(warehouse ? [["warehouse_id", "in", warehouse.map((w) => w.id)]] : [])],
        ["product_id", "warehouse_id", "product_min_qty", "product_max_qty", "qty_to_order", "lead_days", "trigger", "snoozed_until"],
        { context: ctx }),
        orm.searchRead("product.supplierinfo", [["product_tmpl_id", "in", [...new Set(products.map((p) => p.product_tmpl_id[0]))]]],
            ["product_tmpl_id", "product_id", "partner_id", "delay", "price", "sequence", "min_qty"],
            { context: ctx, order: "sequence, price, id" }),
    ]);
    return { products, ids, weekly, returned, lastOut, incoming, outgoing, rules, sellers, today };
}

function stats(values) {
    if (!values.length) {
        return { mean: 0, sd: 0 };
    }
    const mean = values.reduce((t, v) => t + v, 0) / values.length;
    const variance = values.reduce((t, v) => t + (v - mean) ** 2, 0) / values.length;
    return { mean, sd: Math.sqrt(variance) };
}

/**
 * Work out every figure per product and in total.
 */
export function computeDashboard(data, { historyDays, settings, horizonWeeks = 12 }) {
    const today = data.today || DateTime.now().startOf("day");
    if (!data.products.length) {
        return { rows: [], today, empty: true };
    }
    const z = zScore(settings.serviceLevel);
    const weeksInHistory = Math.max(Math.ceil(historyDays / 7), 1);
    const historyStart = today.minus({ days: historyDays - 1 }).startOf("week");
    const weekKeys = [];
    for (let w = historyStart; w <= today; w = w.plus({ weeks: 1 })) {
        weekKeys.push(w.toISODate());
    }

    // demand per product per week
    const demandWeeks = {};
    const demandTotal = {};
    const demandByWeek = Object.fromEntries(weekKeys.map((k) => [k, 0]));
    for (const g of data.weekly) {
        const pid = g.product_id[0];
        const start = DateTime.fromSQL(g["date:week"][0]).startOf("week").toISODate();
        demandWeeks[pid] = demandWeeks[pid] || {};
        demandWeeks[pid][start] = (demandWeeks[pid][start] || 0) + g["product_qty:sum"];
        demandTotal[pid] = (demandTotal[pid] || 0) + g["product_qty:sum"];
    }
    const returnedTotal = Object.fromEntries(data.returned.map((g) => [g.product_id[0], g["product_qty:sum"] || 0]));
    const lastOut = Object.fromEntries(data.lastOut.map((g) => [g.product_id[0], g["date:max"]]));

    // planned documents
    const events = {};
    const lateReceipts = new Map();
    const lateDeliveries = new Map();
    const addEvent = (move, sign) => {
        const pid = move.product_id[0];
        const day = toDay(move.date) || today;
        events[pid] = events[pid] || [];
        events[pid].push({ day: day < today ? today : day, qty: sign * move.product_qty, late: day < today, move });
    };
    for (const move of data.incoming) {
        addEvent(move, 1);
        if (toDay(move.date) < today) {
            const key = move.picking_id ? move.picking_id[0] : `m${move.id}`;
            const entry = lateReceipts.get(key) || { key, picking: move.picking_id, partner: move.partner_id, date: toDay(move.date), products: new Set(), reference: move.reference };
            entry.products.add(move.product_id[0]);
            lateReceipts.set(key, entry);
        }
    }
    for (const move of data.outgoing) {
        addEvent(move, -1);
        if (toDay(move.date) < today) {
            const key = move.picking_id ? move.picking_id[0] : `m${move.id}`;
            const entry = lateDeliveries.get(key) || { key, picking: move.picking_id, partner: move.partner_id, date: toDay(move.date), products: new Set(), reference: move.reference };
            entry.products.add(move.product_id[0]);
            lateDeliveries.set(key, entry);
        }
    }

    // rules and vendors
    const rulesByProduct = {};
    for (const rule of data.rules) {
        const pid = rule.product_id[0];
        rulesByProduct[pid] = rulesByProduct[pid] || [];
        rulesByProduct[pid].push(rule);
    }
    const sellerFor = (product) => data.sellers.find((s) => s.product_id && s.product_id[0] === product.id) ||
        data.sellers.find((s) => !s.product_id && s.product_tmpl_id[0] === product.product_tmpl_id[0]);

    const horizonEnd = today.plus({ weeks: horizonWeeks });
    const futureWeeks = [];
    for (let w = today.startOf("week"); w < horizonEnd; w = w.plus({ weeks: 1 })) {
        futureWeeks.push({ start: w, key: w.toISODate(), value: 0, inValue: 0, outValue: 0, shortages: 0, products: [] });
    }
    const weekIndex = (day) => Math.min(Math.max(Math.floor(day.diff(today.startOf("week"), "weeks").weeks), 0), futureWeeks.length - 1);

    const rows = [];
    for (const product of data.products) {
        const pid = product.id;
        const cost = product.standard_price || 0;
        const onHand = product.qty_available || 0;
        const productEvents = (events[pid] || []).sort((a, b) => a.day - b.day);
        const incoming = productEvents.filter((e) => e.qty > 0).reduce((t, e) => t + e.qty, 0);
        const outgoing = -productEvents.filter((e) => e.qty < 0).reduce((t, e) => t + e.qty, 0);
        const forecast = onHand + incoming - outgoing;
        const shipped = Math.max((demandTotal[pid] || 0) - (returnedTotal[pid] || 0), 0);
        const daily = shipped / historyDays;
        const series = weekKeys.map((k) => demandWeeks[pid]?.[k] || 0);
        const { mean, sd } = stats(series);
        const cv = mean > 0 ? sd / mean : null;
        const sdDaily = sd / Math.sqrt(7);
        const productRules = rulesByProduct[pid] || [];
        const seller = sellerFor(product);
        let lead = productRules.length ? Math.max(...productRules.map((r) => r.lead_days || 0)) : 0;
        if (!lead) {
            lead = seller?.delay || settings.defaultLead || 0;
        }
        const safety = z * sdDaily * Math.sqrt(Math.max(lead, 1));
        const reorderPoint = daily * lead + safety;
        const yearly = daily * 365;
        const holding = cost * (settings.holdingRate / 100);
        const eoq = yearly > 0 && holding > 0 ? Math.sqrt((2 * yearly * settings.orderCost) / holding) : (daily * 30);
        const minQty = productRules.reduce((t, r) => t + (r.product_min_qty || 0), 0);
        const maxQty = productRules.reduce((t, r) => t + (r.product_max_qty || 0), 0);
        const ruleToOrder = productRules.reduce((t, r) => t + (r.qty_to_order || 0), 0);
        let suggested = 0;
        if (productRules.length) {
            suggested = ruleToOrder;
        } else if (daily > 0 && forecast <= reorderPoint) {
            suggested = Math.ceil(Math.max(reorderPoint + eoq - forecast, 0));
        }
        const cover = daily > 0 ? Math.max(forecast, 0) / daily : null;
        // projected balance through planned documents
        let balance = onHand;
        let stockout = onHand < 0 ? today : null;
        let lowest = onHand;
        for (const e of productEvents) {
            balance += e.qty;
            lowest = Math.min(lowest, balance);
            if (balance < 0 && !stockout) {
                stockout = e.day;
            }
        }
        if (!stockout && daily > 0) {
            stockout = today.plus({ days: Math.max(Math.floor(forecast / daily), 0) });
        }
        const last = lastOut[pid] ? toDay(lastOut[pid]) : null;
        const idleDays = last ? Math.round(today.diff(last, "days").days) : null;
        const isDead = onHand > 0 && (idleDays === null || idleDays >= settings.deadDays);
        const target = productRules.length && maxQty ? maxQty : reorderPoint + eoq;
        const excess = daily > 0 ? Math.max(forecast - Math.max(target, daily * (settings.overstockDays || 120)), 0) : (isDead ? onHand : 0);

        let status;
        if (onHand <= 0 && (daily > 0 || outgoing > 0)) {
            status = "out";
        } else if (forecast < 0 || (stockout && stockout <= today.plus({ days: lead }))) {
            status = "critical";
        } else if ((productRules.length && ruleToOrder > 0) || (!productRules.length && daily > 0 && forecast <= reorderPoint)) {
            status = "reorder";
        } else if (daily > 0 && cover !== null && cover < lead + 7) {
            status = "soon";
        } else if (isDead) {
            status = "dead";
        } else if (daily <= 0) {
            status = "nodemand";
        } else if (excess > 0) {
            status = "overstock";
        } else {
            status = "ok";
        }

        // projections by week (value of stock, shortages)
        let running = onHand;
        let wentShort = onHand < 0;
        const weekBalance = futureWeeks.map(() => null);
        let eventIndex = 0;
        futureWeeks.forEach((week, i) => {
            const end = week.start.plus({ weeks: 1 });
            while (eventIndex < productEvents.length && productEvents[eventIndex].day < end) {
                const e = productEvents[eventIndex];
                running += e.qty;
                if (e.qty > 0) {
                    week.inValue += e.qty * cost;
                } else {
                    week.outValue += -e.qty * cost;
                }
                eventIndex++;
            }
            weekBalance[i] = running;
            week.value += Math.max(running, 0) * cost;
            if (running < 0 && !wentShort) {
                wentShort = true;
                week.shortages++;
                week.products.push(pid);
            }
        });

        rows.push({
            id: pid,
            name: product.display_name,
            code: product.default_code || "",
            category: product.categ_id,
            uom: product.uom_id ? product.uom_id[1] : "",
            cost,
            onHand,
            free: product.free_qty || 0,
            reserved: Math.max(onHand - (product.free_qty || 0), 0),
            incoming,
            outgoing,
            forecast,
            lowest,
            value: Math.max(onHand, 0) * cost,
            shipped,
            consumption: shipped * cost,
            daily,
            weeklyMean: mean,
            cv,
            lead,
            safety,
            reorderPoint,
            eoq,
            suggested,
            suggestedValue: suggested * (seller?.price || cost),
            cover,
            stockout,
            lastOut: last,
            idleDays,
            excess,
            excessValue: excess * cost,
            rules: productRules,
            hasRule: productRules.length > 0,
            minQty,
            maxQty,
            vendor: seller ? seller.partner_id : false,
            status,
            late: productEvents.some((e) => e.late && e.qty > 0),
            series,
        });
    }

    // ABC by consumption value, XYZ by variation
    const ranked = rows.filter((r) => r.consumption > 0).sort((a, b) => b.consumption - a.consumption);
    const totalConsumption = ranked.reduce((t, r) => t + r.consumption, 0);
    let cumulative = 0;
    for (const row of ranked) {
        const before = totalConsumption ? (cumulative / totalConsumption) * 100 : 0;
        cumulative += row.consumption;
        row.abc = before < settings.abcA ? "A" : (before < settings.abcB ? "B" : "C");
    }
    for (const row of rows) {
        row.abc = row.abc || "C";
        if (row.cv === null) {
            row.xyz = "Z";
        } else {
            row.xyz = row.cv <= settings.xyzX ? "X" : (row.cv <= settings.xyzY ? "Y" : "Z");
        }
    }

    // totals
    const sum = (list, f) => list.reduce((t, r) => t + (typeof f === "function" ? f(r) : r[f] || 0), 0);
    const stockValue = sum(rows, "value");
    const consumptionYear = totalConsumption * (365 / historyDays);
    const turnover = stockValue > 0 ? consumptionYear / stockValue : 0;
    const byStatus = {};
    for (const key of Object.keys(STATUS)) {
        const list = rows.filter((r) => r.status === key);
        byStatus[key] = { count: list.length, value: sum(list, "value") };
    }
    const matrix = {};
    for (const a of ["A", "B", "C"]) {
        for (const x of ["X", "Y", "Z"]) {
            const list = rows.filter((r) => r.abc === a && r.xyz === x && (r.shipped > 0 || r.onHand > 0));
            matrix[a + x] = { count: list.length, value: sum(list, "value") };
        }
    }
    const categories = {};
    for (const row of rows) {
        const key = row.category ? row.category[0] : 0;
        const c = categories[key] = categories[key] || {
            id: key, name: row.category ? row.category[1] : _t("No category"),
            count: 0, value: 0, risk: 0, consumption: 0, toOrder: 0, excess: 0,
        };
        c.count++;
        c.value += row.value;
        c.consumption += row.consumption;
        c.toOrder += row.suggestedValue;
        c.excess += row.excessValue;
        if (["out", "critical", "reorder"].includes(row.status)) {
            c.risk++;
        }
    }
    for (const c of Object.values(categories)) {
        c.turnover = c.value > 0 ? (c.consumption * (365 / historyDays)) / c.value : 0;
    }
    const demandHistory = weekKeys.map((k) => ({
        key: k,
        label: DateTime.fromISO(k).toFormat("dd LLL"),
        qtyValue: rows.reduce((t, r) => t + (demandWeeks[r.id]?.[k] || 0) * r.cost, 0),
    }));

    return {
        today,
        rows,
        stockValue,
        productsInStock: rows.filter((r) => r.onHand > 0).length,
        out: byStatus.out.count,
        critical: byStatus.critical.count,
        reorder: byStatus.reorder.count,
        soon: byStatus.soon.count,
        toOrderCount: rows.filter((r) => r.suggested > 0).length,
        toOrderValue: sum(rows, "suggestedValue"),
        overstockValue: sum(rows.filter((r) => r.status !== "dead"), "excessValue"),
        overstockCount: rows.filter((r) => r.excess > 0 && r.status !== "dead").length,
        deadValue: sum(rows.filter((r) => r.status === "dead"), "value"),
        deadCount: byStatus.dead.count,
        turnover,
        daysOfInventory: turnover > 0 ? 365 / turnover : null,
        consumptionYear,
        lateReceipts: [...lateReceipts.values()].sort((a, b) => a.date - b.date),
        lateDeliveries: [...lateDeliveries.values()].sort((a, b) => a.date - b.date),
        noRule: rows.filter((r) => !r.hasRule && r.daily > 0),
        byStatus,
        matrix,
        categories: Object.values(categories).sort((a, b) => b.value - a.value),
        futureWeeks,
        demandHistory,
        z,
    };
}
