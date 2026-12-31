import { _t } from "@web/core/l10n/translation";
import { pf } from "./edition";

const { DateTime } = luxon;

export const NO_DEMAND_COVER = 9999;

export const STATUS_INFO = {
    critical: { label: _t("Critical"), tone: "danger", icon: "error" },
    order: { label: _t("Order now"), tone: "warning", icon: "shopping_cart" },
    soon: { label: _t("Running out soon"), tone: "warning", icon: "hourglass_bottom" },
    ok: { label: _t("Covered"), tone: "success", icon: "check_circle" },
    overstock: { label: _t("Overstock"), tone: "info", icon: "inventory_2" },
    nodemand: { label: _t("No demand"), tone: "muted", icon: "remove_circle" },
};

const SETTING_FIELDS = {
    newScreen: "forecast_new_screen",
    range: "forecast_range",
    historyDays: "forecast_history_days",
    soonDays: "forecast_soon_days",
    overstockDays: "forecast_overstock_days",
    includeDraft: "forecast_include_draft",
    showValue: "forecast_show_value",
    refreshOnOpen: "forecast_refresh_on_open",
};

export const DEFAULT_SETTINGS = {
    newScreen: true,
    range: 90,
    historyDays: 90,
    soonDays: 7,
    overstockDays: 120,
    includeDraft: true,
    showValue: true,
    refreshOnOpen: true,
};

export async function loadSettings(orm, companyId) {
    const fieldNames = Object.values(SETTING_FIELDS).map(pf);
    let record = {};
    try {
        [record] = await orm.read("res.company", [companyId], [...fieldNames, "currency_id"]);
    } catch {
        return { ...DEFAULT_SETTINGS };
    }
    const settings = { ...DEFAULT_SETTINGS };
    for (const [key, name] of Object.entries(SETTING_FIELDS)) {
        const value = record?.[pf(name)];
        if (value !== undefined && value !== null && value !== "") {
            settings[key] = value;
        }
    }
    settings.currencyId = record?.currency_id ? record.currency_id[0] : false;
    settings.range = parseInt(settings.range) || 90;
    settings.historyDays = Math.max(parseInt(settings.historyDays) || 90, 1);
    return settings;
}

function notIn(field, viewLocationId) {
    return ["!", [field, "child_of", viewLocationId]];
}

/**
 * Load everything the forecast screen needs for some variants in one warehouse.
 */
export async function loadForecastData(orm, { productIds, warehouse, warehouses, includeDraft, historyDays, context }) {
    const ctx = { ...context, warehouse_id: warehouse.id };
    const view = warehouse.view_location_id[0];
    const states = ["waiting", "confirmed", "partially_available", "assigned"];
    if (includeDraft) {
        states.push("draft");
    }
    const moveFields = ["date", "date_deadline", "product_id", "product_qty", "reference", "origin",
        "picking_id", "picking_type_id", "partner_id", "state", "location_id", "location_dest_id"];
    const base = [["product_id", "in", productIds], ["state", "in", states]];
    const since = DateTime.now().startOf("day").minus({ days: historyDays - 1 });
    const sinceStr = since.toUTC().toFormat("yyyy-MM-dd HH:mm:ss");
    const doneBase = [["product_id", "in", productIds], ["state", "=", "done"], ["date", ">=", sinceStr]];

    const [products, incoming, outgoing, shipped, returned, orderpoints, perWarehouse] = await Promise.all([
        orm.read("product.product", productIds, [
            "display_name", "uom_id", "qty_available", "free_qty", "virtual_available",
            "incoming_qty", "outgoing_qty", "standard_price", "type", "is_storable",
        ], { context: ctx }),
        orm.searchRead("stock.move", [
            ...base, ["location_dest_id", "child_of", view], ...notIn("location_id", view),
        ], moveFields, { order: "date asc, id asc", limit: 2000, context: ctx }),
        orm.searchRead("stock.move", [
            ...base, ["location_id", "child_of", view], ...notIn("location_dest_id", view),
        ], moveFields, { order: "date asc, id asc", limit: 2000, context: ctx }),
        orm.searchRead("stock.move", [
            ...doneBase, ["location_id", "child_of", view],
            ["location_dest_id.usage", "in", ["customer", "production"]],
        ], ["date", "product_qty"], { limit: 20000, context: ctx }),
        orm.searchRead("stock.move", [
            ...doneBase, ["location_dest_id", "child_of", view], ["location_id.usage", "=", "customer"],
        ], ["date", "product_qty"], { limit: 20000, context: ctx }),
        orm.searchRead("stock.warehouse.orderpoint", [
            ["product_id", "in", productIds], ["warehouse_id", "=", warehouse.id],
        ], [
            "product_id", "location_id", "product_min_qty", "product_max_qty", "qty_to_order",
            "lead_days", "trigger", "snoozed_until", "route_id",
            pf("daily_demand"), pf("status"), pf("vendor_id"), pf("order_value"), pf("days_cover"),
        ], { context: ctx }),
        Promise.all(warehouses.map((wh) =>
            orm.read("product.product", productIds, [
                "qty_available", "free_qty", "incoming_qty", "outgoing_qty", "virtual_available",
            ], { context: { ...context, warehouse_id: wh.id } }).then((rows) => ({ warehouse: wh, rows }))
        )),
    ]);

    const pickingIds = [...new Set([...incoming, ...outgoing]
        .filter((m) => m.picking_id).map((m) => m.picking_id[0]))];
    const pickings = pickingIds.length
        ? await orm.read("stock.picking", pickingIds, ["partner_id"], { context: ctx })
        : [];
    const partnerByPicking = Object.fromEntries(pickings.map((p) => [p.id, p.partner_id]));

    return { products, incoming, outgoing, shipped, returned, orderpoints, perWarehouse, partnerByPicking };
}

function toDate(value) {
    if (!value) {
        return DateTime.now().startOf("day");
    }
    return DateTime.fromSQL(value, { zone: "utc" }).setZone("default").startOf("day");
}

function sum(rows, field) {
    return rows.reduce((total, row) => total + (row[field] || 0), 0);
}

/**
 * Turn raw data into every figure shown on the screen.
 */
export function computeForecast(data, { rangeDays, historyDays, settings }) {
    const today = DateTime.now().startOf("day");
    const onHand = sum(data.products, "qty_available");
    const free = sum(data.products, "free_qty");
    const reserved = Math.max(onHand - free, 0);
    const value = data.products.reduce((t, p) => t + (p.qty_available || 0) * (p.standard_price || 0), 0);
    const unitCost = onHand > 0 ? value / onHand
        : (data.products.length ? sum(data.products, "standard_price") / data.products.length : 0);

    // timeline of planned documents
    const events = [];
    for (const move of data.incoming) {
        events.push({ move, qty: move.product_qty, kind: "in" });
    }
    for (const move of data.outgoing) {
        events.push({ move, qty: -move.product_qty, kind: "out" });
    }
    events.sort((a, b) => (a.move.date || "").localeCompare(b.move.date || "") || a.move.id - b.move.id);
    let balance = onHand;
    let stockout = onHand < 0 ? today : null;
    let lowest = onHand;
    const lines = [];
    for (const event of events) {
        const date = toDate(event.move.date);
        balance += event.qty;
        lowest = Math.min(lowest, balance);
        if (balance < 0 && !stockout) {
            stockout = date < today ? today : date;
        }
        const picking = event.move.picking_id;
        lines.push({
            id: event.move.id,
            kind: event.kind,
            date,
            effectiveDate: date < today ? today : date,
            late: date < today,
            qty: Math.abs(event.qty),
            balance,
            short: balance < 0,
            draft: event.move.state === "draft",
            reference: (picking && picking[1]) || event.move.reference || event.move.origin || "",
            origin: event.move.origin || "",
            partner: (picking && data.partnerByPicking[picking[0]]) || event.move.partner_id || false,
            pickingId: picking ? picking[0] : false,
            product: event.move.product_id,
            operation: event.move.picking_type_id ? event.move.picking_type_id[1] : "",
        });
    }
    const incomingQty = sum(data.incoming, "product_qty");
    const outgoingQty = sum(data.outgoing, "product_qty");
    const forecast = onHand + incomingQty - outgoingQty;

    // demand
    const shippedQty = sum(data.shipped, "product_qty");
    const returnedQty = sum(data.returned, "product_qty");
    const demandQty = Math.max(shippedQty - returnedQty, 0);
    const daily = demandQty / historyDays;
    const half = today.minus({ days: Math.floor(historyDays / 2) });
    const recent = data.shipped.filter((m) => toDate(m.date) >= half);
    const recentQty = sum(recent, "product_qty");
    const olderQty = shippedQty - recentQty;
    const trend = olderQty > 0 ? (recentQty - olderQty) / olderQty : (recentQty > 0 ? 1 : 0);
    const last30 = sum(data.shipped.filter((m) => toDate(m.date) >= today.minus({ days: 29 })), "product_qty");
    const buckets = demandBuckets(data.shipped, data.returned, historyDays, today);

    // days of stock and stockout without documents
    const cover = daily > 0 ? Math.max(forecast, 0) / daily : NO_DEMAND_COVER;
    if (!stockout && daily > 0) {
        stockout = today.plus({ days: Math.max(Math.floor(forecast / daily), 0) });
    }
    const nextReceipt = lines.find((l) => l.kind === "in");
    const lateReceipts = lines.filter((l) => l.kind === "in" && l.late).length;
    const lateDeliveries = lines.filter((l) => l.kind === "out" && l.late).length;

    // reordering rules
    const rules = data.orderpoints;
    const minQty = sum(rules, "product_min_qty");
    const maxQty = sum(rules, "product_max_qty");
    const toOrder = sum(rules, "qty_to_order");
    const leadDays = rules.length ? Math.max(...rules.map((r) => r.lead_days || 0)) : 0;

    // suggestion when there is no rule: cover lead time plus the range
    let suggested = toOrder;
    if (!rules.length && daily > 0) {
        const need = daily * (leadDays + settings.soonDays + 30);
        suggested = Math.max(Math.ceil(need - forecast), 0);
    }

    const status = statusFor({ forecast, stockout, today, leadDays, toOrder, daily, cover, maxQty, settings });

    // projection points for the chart
    const horizon = today.plus({ days: rangeDays });
    const points = [{ x: today.toMillis(), y: onHand }];
    let running = onHand;
    for (const line of lines) {
        if (line.effectiveDate > horizon) {
            break;
        }
        const x = line.effectiveDate.toMillis();
        running += line.kind === "in" ? line.qty : -line.qty;
        points.push({ x, y: running, line });
    }
    points.push({ x: horizon.toMillis(), y: running });
    // what happens if recent demand continues: planned receipts arrive, demand
    // consumes stock day after day (planned deliveries are replaced by demand)
    const trendPoints = [];
    if (daily > 0) {
        const receipts = lines.filter((l) => l.kind === "in");
        const step = Math.max(Math.floor(rangeDays / 45), 1);
        for (let d = 0; d <= rangeDays; d += step) {
            const day = today.plus({ days: d });
            const arrived = receipts.filter((l) => l.effectiveDate <= day).reduce((t, l) => t + l.qty, 0);
            trendPoints.push({ x: day.toMillis(), y: onHand + arrived - daily * d });
        }
    }

    const perWarehouse = data.perWarehouse.map(({ warehouse, rows }) => ({
        warehouse,
        onHand: sum(rows, "qty_available"),
        free: sum(rows, "free_qty"),
        incoming: sum(rows, "incoming_qty"),
        outgoing: sum(rows, "outgoing_qty"),
        forecast: sum(rows, "virtual_available"),
    })).filter((w) => w.onHand || w.incoming || w.outgoing || w.forecast);

    return {
        today, horizon, onHand, free, reserved, value, unitCost,
        incoming: incomingQty, outgoing: outgoingQty, forecast, lowest,
        daily, demandQty, last30, trend, buckets,
        cover, stockout, nextReceipt, lateReceipts, lateDeliveries,
        rules, minQty, maxQty, toOrder, leadDays, suggested,
        suggestedValue: suggested * unitCost,
        status, lines, points, trendPoints, perWarehouse,
    };
}

export function statusFor({ forecast, stockout, today, leadDays, toOrder, daily, cover, maxQty, settings }) {
    if (forecast < 0 || (stockout && stockout <= today.plus({ days: leadDays }))) {
        return "critical";
    }
    if (toOrder > 0) {
        return "order";
    }
    if (daily > 0 && cover < leadDays + settings.soonDays) {
        return "soon";
    }
    if (daily <= 0) {
        return maxQty && forecast > maxQty ? "overstock" : "nodemand";
    }
    if (settings.overstockDays && cover > settings.overstockDays) {
        return "overstock";
    }
    return "ok";
}

function demandBuckets(shipped, returned, historyDays, today) {
    const monthly = historyDays > 180;
    const unit = monthly ? "month" : "week";
    const start = today.minus({ days: historyDays - 1 }).startOf(unit);
    const buckets = [];
    for (let cursor = start; cursor <= today; cursor = cursor.plus({ [unit + "s"]: 1 })) {
        buckets.push({
            start: cursor,
            label: monthly ? cursor.toFormat("LLL yy") : cursor.toFormat("dd LLL"),
            qty: 0,
        });
    }
    const place = (rows, sign) => {
        for (const row of rows) {
            const key = toDate(row.date).startOf(unit);
            const bucket = buckets.find((b) => +b.start === +key);
            if (bucket) {
                bucket.qty += sign * (row.product_qty || 0);
            }
        }
    };
    place(shipped, 1);
    place(returned, -1);
    for (const bucket of buckets) {
        bucket.qty = Math.max(bucket.qty, 0);
    }
    return { unit, buckets };
}
