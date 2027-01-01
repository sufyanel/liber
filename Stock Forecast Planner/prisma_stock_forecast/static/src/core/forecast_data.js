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

// ----------------------------------------------------------------------
// planning settings (shared with the dashboard)
// ----------------------------------------------------------------------

const PLANNING_FIELDS = {
    serviceLevel: ["forecast_service_level", 95],
    defaultLead: ["forecast_default_lead", 7],
    orderCost: ["forecast_order_cost", 50],
    holdingRate: ["forecast_holding_rate", 25],
    deadDays: ["forecast_dead_days", 90],
    xyzX: ["forecast_xyz_x", 0.5],
    xyzY: ["forecast_xyz_y", 1.0],
};

export async function loadProductPlanning(orm, companyId) {
    const names = Object.values(PLANNING_FIELDS).map(([name]) => pf(name));
    let record = {};
    try {
        [record] = await orm.read("res.company", [companyId], names);
    } catch {
        record = {};
    }
    const settings = {};
    for (const [key, [name, fallback]] of Object.entries(PLANNING_FIELDS)) {
        const value = record?.[pf(name)];
        settings[key] = value || value === 0 ? value : fallback;
    }
    settings.serviceLevel = settings.serviceLevel || 95;
    return settings;
}

/** Standard normal quantile (Acklam), turns a service level into a safety factor. */
export function serviceFactor(percent) {
    const p = Math.min(Math.max(percent / 100, 0.5), 0.9999);
    const a = [-39.6968302866538, 220.946098424521, -275.928510446969, 138.357751867269, -30.6647980661472, 2.50662827745924];
    const b = [-54.4760987982241, 161.585836858041, -155.698979859887, 66.8013118877197, -13.2806815528857];
    const c = [-0.00778489400243029, -0.322396458041136, -2.40075827716184, -2.54973253934373, 4.37466414146497, 2.93816398269878];
    const d = [0.00778469570904146, 0.32246712907004, 2.445134137143, 3.75440866190742];
    if (p > 0.97575) {
        const q = Math.sqrt(-2 * Math.log(1 - p));
        return -(((((c[0] * q + c[1]) * q + c[2]) * q + c[3]) * q + c[4]) * q + c[5]) /
            ((((d[0] * q + d[1]) * q + d[2]) * q + d[3]) * q + 1);
    }
    const q = p - 0.5;
    const r = q * q;
    return (((((a[0] * r + a[1]) * r + a[2]) * r + a[3]) * r + a[4]) * r + a[5]) * q /
        (((((b[0] * r + b[1]) * r + b[2]) * r + b[3]) * r + b[4]) * r + 1);
}

// ----------------------------------------------------------------------
// loading
// ----------------------------------------------------------------------

const MOVE_FIELDS = ["date", "date_deadline", "product_id", "product_qty", "reference", "origin",
    "picking_id", "picking_type_id", "partner_id", "state", "location_id", "location_dest_id",
    "location_usage", "location_dest_usage"];

const DONE_FIELDS = ["date", "product_id", "product_qty", "reference", "origin", "picking_id",
    "partner_id", "location_id", "location_dest_id", "location_usage", "location_dest_usage"];

async function safe(promise, fallback) {
    try {
        return await promise;
    } catch {
        return fallback;
    }
}

/**
 * Load everything the product forecast needs for some variants in one or
 * more warehouses.
 */
export async function loadForecastData(orm, {
    productIds, templateId, selected, warehouses, includeDraft, historyDays, context,
}) {
    const whIds = selected.map((w) => w.id);
    const views = selected.map((w) => w.view_location_id[0]);
    const ctx = { ...context, warehouse_id: whIds.length === 1 ? whIds[0] : whIds };
    const states = ["waiting", "confirmed", "partially_available", "assigned"];
    if (includeDraft) {
        states.push("draft");
    }
    const base = [["product_id", "in", productIds], ["state", "in", states]];
    const today = DateTime.now().startOf("day");
    const lookback = Math.max(historyDays, 365);
    const since = today.minus({ days: lookback - 1 }).toUTC().toFormat("yyyy-MM-dd HH:mm:ss");
    const inside = (field) => [[field, "child_of", views]];
    const outside = (field) => ["!", [field, "child_of", views]];
    const doneDomain = (from) => [
        ["product_id", "in", productIds], ["state", "=", "done"], ["date", ">=", from],
        "|", "&", ...inside("location_id"), ...outside("location_dest_id"),
        "&", ...inside("location_dest_id"), ...outside("location_id"),
    ];
    const historySince = today.minus({ days: historyDays - 1 }).toUTC().toFormat("yyyy-MM-dd HH:mm:ss");
    const shippedDomain = [["product_id", "in", productIds], ["state", "=", "done"], ["date", ">=", historySince],
        ...inside("location_id"), ["location_dest_id.usage", "=", "customer"]];

    const [products, incoming, outgoing, doneGroups, orderpoints, perWarehouse, sellers, quants, lotFields, insideIds,
        recent, lastReceipts, customerGroups, orderGroups] =
        await Promise.all([
            orm.read("product.product", productIds, [
                "display_name", "default_code", "categ_id", "uom_id", "qty_available", "free_qty",
                "virtual_available", "incoming_qty", "outgoing_qty", "standard_price", "lst_price",
                "tracking", "is_storable", "weight", "volume",
            ], { context: ctx }),
            orm.searchRead("stock.move", [...base, ...inside("location_dest_id"), ...outside("location_id")],
                MOVE_FIELDS, { order: "date asc, id asc", limit: 3000, context: ctx }),
            orm.searchRead("stock.move", [...base, ...inside("location_id"), ...outside("location_dest_id")],
                MOVE_FIELDS, { order: "date asc, id asc", limit: 3000, context: ctx }),
            // past moves as daily totals: a busy product can have tens of thousands
            orm.formattedReadGroup("stock.move", doneDomain(since),
                ["date:day", "location_id", "location_dest_id"], ["product_qty:sum", "__count"], { context: ctx }),
            orm.searchRead("stock.warehouse.orderpoint", [
                ["product_id", "in", productIds], ["warehouse_id", "in", warehouses.map((w) => w.id)],
            ], [
                "product_id", "warehouse_id", "location_id", "product_min_qty", "product_max_qty",
                "qty_to_order", "lead_days", "trigger", "snoozed_until", "route_id",
                pf("daily_demand"), pf("status"), pf("vendor_id"), pf("order_value"), pf("days_cover"),
            ], { context: ctx }),
            Promise.all(warehouses.map((wh) =>
                orm.read("product.product", productIds, [
                    "qty_available", "free_qty", "incoming_qty", "outgoing_qty", "virtual_available",
                ], { context: { ...context, warehouse_id: wh.id } }).then((rows) => ({ warehouse: wh, rows }))
            )),
            safe(orm.searchRead("product.supplierinfo", [
                "|", ["product_id", "in", productIds],
                "&", ["product_id", "=", false], ["product_tmpl_id", "=", templateId || 0],
            ], ["partner_id", "product_id", "product_code", "price", "min_qty", "delay", "currency_id",
                "date_start", "date_end", "sequence"], { order: "sequence, min_qty, price", context: ctx }), []),
            safe(orm.searchRead("stock.quant", [
                ["product_id", "in", productIds], ["location_id", "child_of", views],
                ["location_id.usage", "=", "internal"],
            ], ["location_id", "lot_id", "quantity", "reserved_quantity", "in_date", "product_id"],
            { limit: 2000, context: ctx }), []),
            safe(orm.call("stock.lot", "fields_get", [], { attributes: ["type"] }), {}),
            orm.search("stock.location", [["id", "child_of", views]], { context: { ...ctx, active_test: false } }),
            orm.searchRead("stock.move", doneDomain(since), DONE_FIELDS,
                { order: "date desc, id desc", limit: 200, context: ctx }),
            orm.searchRead("stock.move", [["product_id", "in", productIds], ["state", "=", "done"],
                ...inside("location_dest_id"), ["location_id.usage", "=", "supplier"]],
            ["date", "product_qty"], { order: "date desc, id desc", limit: 1, context: ctx }),
            safe(orm.formattedReadGroup("stock.move", shippedDomain, ["picking_id.partner_id"], ["__count"], { context: ctx }), []),
            orm.formattedReadGroup("stock.move", [["product_id", "in", productIds], ["state", "=", "done"],
                ["date", ">=", historySince], ...inside("location_id"),
                ["location_dest_id.usage", "in", ["customer", "production"]]], [], ["picking_id:count_distinct", "__count"], { context: ctx }),
        ]);

    // turn the daily totals into move like rows for the calculations below
    const locationIds = [...new Set(doneGroups.flatMap((g) => [g.location_id?.[0], g.location_dest_id?.[0]]).filter(Boolean))];
    const usage = {};
    if (locationIds.length) {
        const locations = await orm.read("stock.location", locationIds, ["usage"], { context: { ...ctx, active_test: false } });
        for (const loc of locations) {
            usage[loc.id] = loc.usage;
        }
    }
    const done = doneGroups.filter((g) => g["date:day"]).map((g, index) => ({
        id: -(index + 1),
        date: g["date:day"][0],
        product_qty: g["product_qty:sum"] || 0,
        count: g.__count || 0,
        location_id: g.location_id,
        location_dest_id: g.location_dest_id,
        location_usage: usage[g.location_id?.[0]],
        location_dest_usage: usage[g.location_dest_id?.[0]],
        picking_id: false,
        partner_id: false,
    })).sort((a, b) => a.date.localeCompare(b.date));
    const customerIds = customerGroups.map((g) => g["picking_id.partner_id"]?.[0]).filter(Boolean);
    const orderCount = (orderGroups[0]?.["picking_id:count_distinct"] || 0) ||
        (orderGroups[0]?.__count || 0);

    let lots = [];
    const lotIds = [...new Set(quants.filter((q) => q.lot_id && q.quantity > 0).map((q) => q.lot_id[0]))];
    if (lotIds.length && lotFields.expiration_date) {
        lots = await safe(orm.read("stock.lot", lotIds, ["name", "expiration_date"], { context: ctx }), []);
    }

    const pickingIds = [...new Set([...incoming, ...outgoing, ...recent]
        .filter((m) => m.picking_id).map((m) => m.picking_id[0]))];
    const pickings = pickingIds.length
        ? await orm.read("stock.picking", pickingIds, ["partner_id"], { context: ctx })
        : [];
    const partnerByPicking = Object.fromEntries(pickings.map((p) => [p.id, p.partner_id]));

    return {
        products, incoming, outgoing, done, recent, orderpoints, perWarehouse, sellers, quants, lots,
        partnerByPicking, views, whIds, insideIds, customerIds, orderCount,
        lastReceipt: lastReceipts[0] ? { ...lastReceipts[0], _day: toDate(lastReceipts[0].date) } : null,
    };
}

// ----------------------------------------------------------------------
// figures
// ----------------------------------------------------------------------

function toDate(value) {
    if (!value) {
        return DateTime.now().startOf("day");
    }
    return DateTime.fromSQL(value, { zone: "utc" }).setZone("default").startOf("day");
}

function sum(rows, field) {
    return rows.reduce((total, row) => total + (row[field] || 0), 0);
}

const IN_KIND = { supplier: "purchase", production: "production", customer: "return", inventory: "adjust" };
const OUT_KIND = { customer: "sale", production: "production", supplier: "vendor_return", inventory: "scrap" };

export const IN_LABELS = {
    purchase: _t("From vendors"),
    production: _t("From manufacturing"),
    transfer: _t("From other locations"),
    return: _t("Customer returns"),
    adjust: _t("Adjustments"),
};

export const OUT_LABELS = {
    sale: _t("To customers"),
    production: _t("To manufacturing"),
    transfer: _t("To other locations"),
    vendor_return: _t("Returns to vendors"),
    scrap: _t("Scrap and adjustments"),
};

function emptyBreakdown(labels) {
    return Object.fromEntries(Object.keys(labels).map((k) => [k, { key: k, qty: 0, count: 0, late: 0, ids: [] }]));
}

function stdDev(values) {
    if (values.length < 2) {
        return 0;
    }
    const mean = values.reduce((t, v) => t + v, 0) / values.length;
    const variance = values.reduce((t, v) => t + (v - mean) ** 2, 0) / (values.length - 1);
    return Math.sqrt(variance);
}

/**
 * Turn raw data into every figure shown on the screen.
 */
export function computeForecast(data, { rangeDays, historyDays, settings, planning, routeLead }) {
    const today = DateTime.now().startOf("day");
    const onHand = sum(data.products, "qty_available");
    const free = sum(data.products, "free_qty");
    const reserved = Math.max(onHand - free, 0);
    const value = data.products.reduce((t, p) => t + (p.qty_available || 0) * (p.standard_price || 0), 0);
    const avg = (field) => (data.products.length ? sum(data.products, field) / data.products.length : 0);
    const unitCost = onHand > 0 ? value / onHand : avg("standard_price");
    const salesPrice = avg("lst_price");
    const retailValue = data.products.reduce((t, p) => t + Math.max(p.qty_available || 0, 0) * (p.lst_price || 0), 0);
    const margin = salesPrice && unitCost ? (salesPrice - unitCost) / salesPrice : null;

    // ---- planned documents
    const inBreak = emptyBreakdown(IN_LABELS);
    const outBreak = emptyBreakdown(OUT_LABELS);
    const events = [];
    for (const move of data.incoming) {
        const kind = IN_KIND[move.location_usage] || "transfer";
        events.push({ move, qty: move.product_qty, kind: "in", source: kind });
    }
    for (const move of data.outgoing) {
        const kind = OUT_KIND[move.location_dest_usage] || "transfer";
        events.push({ move, qty: -move.product_qty, kind: "out", source: kind });
    }
    events.sort((a, b) => (a.move.date || "").localeCompare(b.move.date || "") || a.move.id - b.move.id);
    let balance = onHand;
    const lines = [];
    for (const event of events) {
        const date = toDate(event.move.date);
        balance += event.qty;
        const picking = event.move.picking_id;
        const late = date < today;
        const bucket = (event.kind === "in" ? inBreak : outBreak)[event.source];
        bucket.qty += Math.abs(event.qty);
        bucket.count += 1;
        bucket.late += late ? 1 : 0;
        bucket.ids.push(event.move.id);
        lines.push({
            id: event.move.id,
            kind: event.kind,
            source: event.source,
            sourceLabel: (event.kind === "in" ? IN_LABELS : OUT_LABELS)[event.source],
            date,
            deadline: event.move.date_deadline ? toDate(event.move.date_deadline) : null,
            effectiveDate: late ? today : date,
            late,
            qty: Math.abs(event.qty),
            balance,
            short: balance < 0,
            draft: event.move.state === "draft",
            state: event.move.state,
            reference: (picking && picking[1]) || event.move.reference || event.move.origin || "",
            origin: event.move.origin || "",
            partner: (picking && data.partnerByPicking[picking[0]]) || event.move.partner_id || false,
            pickingId: picking ? picking[0] : false,
            product: event.move.product_id,
            operation: event.move.picking_type_id ? event.move.picking_type_id[1] : "",
            from: event.move.location_id ? event.move.location_id[1] : "",
            to: event.move.location_dest_id ? event.move.location_dest_id[1] : "",
        });
    }
    // stockout and lowest point use the balance at the end of each day, so
    // late receipts and late deliveries (all due today) net out first
    let stockout = null;
    let lowest = onHand;
    let lowestDate = today;
    {
        let running = onHand;
        const days = [];
        for (const line of lines) {
            const last = days[days.length - 1];
            if (last && +last.day === +line.effectiveDate) {
                last.delta += line.kind === "in" ? line.qty : -line.qty;
            } else {
                days.push({ day: line.effectiveDate, delta: line.kind === "in" ? line.qty : -line.qty });
            }
        }
        if (onHand < 0 && !(days.length && +days[0].day === +today)) {
            stockout = today;
        }
        for (const { day, delta } of days) {
            running += delta;
            if (running < lowest) {
                lowest = running;
                lowestDate = day;
            }
            if (running < 0 && !stockout) {
                stockout = day;
            }
        }
    }
    const incomingQty = sum(data.incoming, "product_qty");
    const outgoingQty = sum(data.outgoing, "product_qty");
    const forecast = onHand + incomingQty - outgoingQty;
    const balanceAt = (days) => {
        const limit = today.plus({ days });
        let qty = onHand;
        for (const line of lines) {
            if (line.effectiveDate <= limit) {
                qty += line.kind === "in" ? line.qty : -line.qty;
            }
        }
        return qty;
    };
    const horizons = [7, 30, 60, 90].map((days) => ({ days, qty: balanceAt(days) }));
    const lateReceipts = lines.filter((l) => l.kind === "in" && l.late);
    const lateDeliveries = lines.filter((l) => l.kind === "out" && l.late);
    const nextReceipt = lines.find((l) => l.kind === "in");
    const nextDelivery = lines.find((l) => l.kind === "out");

    // ---- history (done moves)
    const isConsumption = (m) => !m._inbound && ["customer", "production"].includes(m.location_dest_usage);
    const insideSet = new Set(data.insideIds);
    for (const move of data.done) {
        move._inbound = !insideSet.has(move.location_id[0]);
        move._day = toDate(move.date);
    }
    const consumed = data.done.filter(isConsumption);
    const returns = data.done.filter((m) => m._inbound && m.location_usage === "customer");
    const receivedFromVendors = data.done.filter((m) => m._inbound && m.location_usage === "supplier");
    const window = (rows, days) => rows.filter((m) => m._day >= today.minus({ days: days - 1 }));
    const qtyIn = (rows, days) => sum(window(rows, days), "product_qty");
    const historyConsumed = window(consumed, historyDays);
    const historyReturns = window(returns, historyDays);
    const demandQty = Math.max(sum(historyConsumed, "product_qty") - sum(historyReturns, "product_qty"), 0);
    const daily = demandQty / historyDays;
    const sold = { d30: qtyIn(consumed, 30), d90: qtyIn(consumed, 90), d365: qtyIn(consumed, 365) };
    const soldValue = sold.d365 * unitCost;
    const returnQty = sum(historyReturns, "product_qty");
    const returnRate = sum(historyConsumed, "product_qty") ? returnQty / sum(historyConsumed, "product_qty") : 0;
    const half = today.minus({ days: Math.floor(historyDays / 2) });
    const recentQty = sum(historyConsumed.filter((m) => m._day >= half), "product_qty");
    const olderQty = sum(historyConsumed, "product_qty") - recentQty;
    const trend = olderQty > 0 ? (recentQty - olderQty) / olderQty : (recentQty > 0 ? 1 : 0);
    const partnerOf = (m) => (m.picking_id && data.partnerByPicking[m.picking_id[0]]) || m.partner_id;
    const customers = new Set(data.customerIds);
    const orders = { size: data.orderCount };
    const avgOrder = orders.size ? sum(historyConsumed, "product_qty") / orders.size : 0;
    const lastSale = consumed.length ? consumed[consumed.length - 1]._day : null;
    const lastReceipt = data.lastReceipt;
    const received = qtyIn(receivedFromVendors, historyDays);

    // weekly demand for variability
    const weeks = [];
    const weekCount = Math.max(Math.round(historyDays / 7), 1);
    const firstWeek = today.minus({ days: weekCount * 7 - 1 });
    for (let i = 0; i < weekCount; i++) {
        weeks.push(0);
    }
    for (const move of historyConsumed) {
        const index = Math.floor(move._day.diff(firstWeek, "days").days / 7);
        if (index >= 0 && index < weekCount) {
            weeks[index] += move.product_qty;
        }
    }
    for (const move of historyReturns) {
        const index = Math.floor(move._day.diff(firstWeek, "days").days / 7);
        if (index >= 0 && index < weekCount) {
            weeks[index] -= move.product_qty;
        }
    }
    const weekMean = weeks.reduce((t, v) => t + v, 0) / weekCount;
    const weekSigma = stdDev(weeks);
    const cv = weekMean > 0 ? weekSigma / weekMean : 0;
    const bestWeek = Math.max(...weeks, 0);
    const weeksWithDemand = weeks.filter((w) => w > 0).length;
    let xyz = "";
    if (weekMean > 0) {
        xyz = cv <= planning.xyzX ? "X" : cv <= planning.xyzY ? "Y" : "Z";
    }
    const buckets = demandBuckets(historyConsumed, historyReturns, historyDays, today);

    // ---- reordering rules and lead time
    const rules = data.orderpoints.filter((r) => data.whIds.includes(r.warehouse_id[0]));
    const minQty = sum(rules, "product_min_qty");
    const maxQty = sum(rules, "product_max_qty");
    const toOrder = sum(rules, "qty_to_order");
    const activeSellers = data.sellers.filter((s) =>
        (!s.date_start || s.date_start <= today.toISODate()) && (!s.date_end || s.date_end >= today.toISODate()));
    const mainSeller = activeSellers[0] || null;
    let leadDays;
    let leadSource;
    if (rules.length) {
        leadDays = Math.max(...rules.map((r) => r.lead_days || 0));
        leadSource = _t("reordering rule");
    } else if (routeLead) {
        leadDays = routeLead;
        leadSource = _t("routes");
    } else if (mainSeller) {
        leadDays = mainSeller.delay || 0;
        leadSource = _t("vendor");
    } else {
        leadDays = planning.defaultLead;
        leadSource = _t("default in Settings");
    }

    // ---- planning figures
    const z = serviceFactor(planning.serviceLevel);
    const dailySigma = weekSigma / Math.sqrt(7);
    const safety = daily > 0 ? z * dailySigma * Math.sqrt(Math.max(leadDays, 1)) : 0;
    const reorderPoint = daily * leadDays + safety;
    const holding = unitCost * (planning.holdingRate / 100);
    const yearly = daily * 365;
    const eoq = holding > 0 && yearly > 0 ? Math.sqrt((2 * yearly * planning.orderCost) / holding) : 0;
    // nothing on hand while there is demand: out today, as on the dashboard
    const outNow = onHand <= 0 && (daily > 0 || outgoingQty > 0);
    if (outNow) {
        stockout = today;
    }
    const cover = outNow ? 0 : daily > 0 ? Math.max(forecast, 0) / daily : NO_DEMAND_COVER;
    if (!stockout && daily > 0) {
        stockout = today.plus({ days: Math.max(Math.floor(forecast / daily), 0) });
    }
    const orderBy = stockout ? stockout.minus({ days: leadDays }) : null;
    let suggested = toOrder;
    if (!rules.length && daily > 0 && forecast <= reorderPoint) {
        suggested = Math.max(Math.ceil(reorderPoint + Math.max(eoq, daily * 30) - forecast), 0);
    }
    const turnover = value > 0 ? (yearly * unitCost) / value : 0;
    const daysOfInventory = turnover > 0 ? 365 / turnover : 0;
    const overstockLimit = maxQty || (settings.overstockDays && daily > 0 ? daily * settings.overstockDays : 0);
    const overstock = overstockLimit && forecast > overstockLimit ? forecast - overstockLimit : 0;
    const dead = onHand > 0 && (!lastSale || lastSale < today.minus({ days: planning.deadDays }));

    const status = statusFor({ forecast, stockout, today, leadDays, toOrder, daily, cover, maxQty, settings });

    // ---- chart points
    const horizon = today.plus({ days: rangeDays });
    const points = [{ x: today.toMillis(), y: onHand }];
    let running = onHand;
    for (const line of lines) {
        if (line.effectiveDate > horizon) {
            break;
        }
        running += line.kind === "in" ? line.qty : -line.qty;
        const x = line.effectiveDate.toMillis();
        const last = points[points.length - 1];
        if (last.x === x && last.line) {
            last.y = running;
            last.lines.push(line);
        } else {
            points.push({ x, y: running, line, lines: [line] });
        }
    }
    points.push({ x: horizon.toMillis(), y: running });
    const trendPoints = [];
    if (daily > 0) {
        const receipts = lines.filter((l) => l.kind === "in");
        // deliveries already due still have to leave, demand covers the rest
        const overdue = lines.filter((l) => l.kind === "out" && l.late).reduce((t, l) => t + l.qty, 0);
        const step = Math.max(Math.floor(rangeDays / 45), 1);
        for (let d = 0; d <= rangeDays; d += step) {
            const day = today.plus({ days: d });
            const arrived = receipts.filter((l) => l.effectiveDate <= day).reduce((t, l) => t + l.qty, 0);
            trendPoints.push({ x: day.toMillis(), y: onHand + arrived - overdue - daily * d });
        }
    }

    // ---- warehouses, locations, lots, vendors, history list
    const perWarehouse = data.perWarehouse.map(({ warehouse, rows }) => {
        const whRules = data.orderpoints.filter((r) => r.warehouse_id[0] === warehouse.id);
        return {
            warehouse,
            selected: data.whIds.includes(warehouse.id),
            onHand: sum(rows, "qty_available"),
            free: sum(rows, "free_qty"),
            reserved: Math.max(sum(rows, "qty_available") - sum(rows, "free_qty"), 0),
            incoming: sum(rows, "incoming_qty"),
            outgoing: sum(rows, "outgoing_qty"),
            forecast: sum(rows, "virtual_available"),
            min: sum(whRules, "product_min_qty"),
            max: sum(whRules, "product_max_qty"),
            rules: whRules.length,
        };
    });
    const byLocation = {};
    for (const quant of data.quants) {
        const key = quant.location_id[0];
        const row = byLocation[key] || (byLocation[key] = {
            id: key, name: quant.location_id[1], qty: 0, reserved: 0, lots: new Set(), oldest: null,
        });
        row.qty += quant.quantity || 0;
        row.reserved += quant.reserved_quantity || 0;
        if (quant.lot_id) {
            row.lots.add(quant.lot_id[0]);
        }
        if (quant.in_date && quant.quantity > 0) {
            const d = toDate(quant.in_date);
            row.oldest = !row.oldest || d < row.oldest ? d : row.oldest;
        }
    }
    const locations = Object.values(byLocation)
        .filter((r) => r.qty || r.reserved)
        .map((r) => ({ ...r, lots: r.lots.size }))
        .sort((a, b) => b.qty - a.qty);
    const quantDates = data.quants.filter((q) => q.quantity > 0 && q.in_date).map((q) => toDate(q.in_date));
    const oldestStock = quantDates.length ? quantDates.reduce((a, b) => (a < b ? a : b)) : null;
    const lotCount = new Set(data.quants.filter((q) => q.lot_id && q.quantity > 0).map((q) => q.lot_id[0])).size;
    const expiring = data.lots.filter((l) => l.expiration_date).map((l) => ({
        ...l, day: toDate(l.expiration_date),
        qty: sum(data.quants.filter((q) => q.lot_id && q.lot_id[0] === l.id), "quantity"),
    })).sort((a, b) => a.day - b.day);
    const expired = expiring.filter((l) => l.day < today);

    const vendors = data.sellers.map((s) => ({
        ...s,
        active: activeSellers.includes(s),
        variant: s.product_id ? s.product_id[1] : "",
    }));
    const cheapest = activeSellers.length ? Math.min(...activeSellers.map((s) => s.price || 0)) : 0;

    for (const move of data.recent) {
        move._inbound = !insideSet.has(move.location_id[0]);
    }
    const history = data.recent.map((m) => ({
        id: m.id,
        date: toDate(m.date),
        reference: (m.picking_id && m.picking_id[1]) || m.reference || m.origin || "",
        pickingId: m.picking_id ? m.picking_id[0] : false,
        partner: partnerOf(m) || false,
        kind: m._inbound ? "in" : "out",
        label: m._inbound ? (IN_LABELS[IN_KIND[m.location_usage] || "transfer"])
            : (OUT_LABELS[OUT_KIND[m.location_dest_usage] || "transfer"]),
        qty: m.product_qty,
        product: m.product_id,
    }));

    return {
        today, horizon, onHand, free, reserved, value, unitCost, salesPrice, retailValue, margin,
        incoming: incomingQty, outgoing: outgoingQty, forecast, lowest, lowestDate, horizons,
        inBreak: Object.values(inBreak), outBreak: Object.values(outBreak),
        lateReceipts, lateDeliveries, nextReceipt, nextDelivery,
        daily, demandQty, sold, soldValue, returnQty, returnRate, trend, customers: customers.size,
        orders: orders.size, avgOrder, lastSale, lastReceipt, received, buckets,
        weekMean, weekSigma, cv, xyz, bestWeek, weeksWithDemand, weekCount,
        rules, minQty, maxQty, toOrder, leadDays, leadSource, mainSeller,
        z, safety, reorderPoint, eoq, cover, stockout, orderBy, suggested,
        suggestedValue: suggested * (mainSeller?.price || unitCost),
        turnover, daysOfInventory, overstock, dead, status,
        lines, points, trendPoints, perWarehouse, locations, oldestStock, lotCount, expiring, expired,
        vendors, cheapest, history,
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
