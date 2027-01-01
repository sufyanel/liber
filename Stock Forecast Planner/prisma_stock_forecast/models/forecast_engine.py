# Stock Forecast Planner: planning engine.
#
# Builds one planning line per product and warehouse, plus one line per
# product for all warehouses of the company together, from grouped database
# queries only. The Odoo Online edition runs the same functions inside a
# server action, so this file keeps to what server actions accept: plain
# functions, loops instead of nested closures, no imports besides datetime.
import datetime

PLANNED_STATES = ['waiting', 'confirmed', 'partially_available', 'assigned']
CONSUMING = ('customer', 'production')
NO_DEMAND_COVER = 9999.0
HORIZON_WEEKS = 12
STATUS_ORDER = {'out': 0, 'critical': 1, 'reorder': 2, 'soon': 3, 'ok': 4, 'overstock': 5,
                'dead': 6, 'nodemand': 7}
BATCH = 1000

SETTING_DEFAULTS = {
    'forecast_history_days': 90,
    'forecast_soon_days': 7,
    'forecast_overstock_days': 120,
    'forecast_include_draft': True,
    'forecast_service_level': 95.0,
    'forecast_default_lead': 7,
    'forecast_order_cost': 50.0,
    'forecast_holding_rate': 25.0,
    'forecast_dead_days': 90,
    'forecast_abc_a': 80.0,
    'forecast_abc_b': 95.0,
    'forecast_xyz_x': 0.5,
    'forecast_xyz_y': 1.0,
}


def engine_settings(company, prefix):
    values = {}
    for key, fallback in SETTING_DEFAULTS.items():
        value = company[prefix + key]
        if key == 'forecast_include_draft':
            values[key] = bool(value)
        elif value or value == 0:
            values[key] = value
        else:
            values[key] = fallback
    values['forecast_history_days'] = max(int(values['forecast_history_days'] or 90), 1)
    if not values['forecast_service_level']:
        values['forecast_service_level'] = 95.0
    return values


def z_score(percent):
    """Standard normal quantile (Acklam), turns a service level into a safety factor."""
    p = min(max(percent / 100.0, 0.5), 0.9999)
    a = [-39.6968302866538, 220.946098424521, -275.928510446969, 138.357751867269,
         -30.6647980661472, 2.50662827745924]
    b = [-54.4760987982241, 161.585836858041, -155.698979859887, 66.8013118877197,
         -13.2806815528857]
    c = [-0.00778489400243029, -0.322396458041136, -2.40075827716184, -2.54973253934373,
         4.37466414146497, 2.93816398269878]
    d = [0.00778469570904146, 0.32246712907004, 2.445134137143, 3.75440866190742]
    if p > 0.97575:
        q = (-2 * _log(1 - p)) ** 0.5
        return -(((((c[0] * q + c[1]) * q + c[2]) * q + c[3]) * q + c[4]) * q + c[5]) / \
            ((((d[0] * q + d[1]) * q + d[2]) * q + d[3]) * q + 1)
    q = p - 0.5
    r = q * q
    return (((((a[0] * r + a[1]) * r + a[2]) * r + a[3]) * r + a[4]) * r + a[5]) * q / \
        (((((b[0] * r + b[1]) * r + b[2]) * r + b[3]) * r + b[4]) * r + 1)


def _log(x):
    # natural logarithm without the math module (server actions have none)
    if x <= 0:
        return -50.0
    k = 0
    while x > 2:
        x = x / 2.718281828459045
        k += 1
    while x < 0.5:
        x = x * 2.718281828459045
        k -= 1
    y = (x - 1) / (x + 1)
    y2 = y * y
    total = 0.0
    term = y
    n = 1
    while n < 60:
        total += term / n
        term = term * y2
        n += 2
    return 2 * total + k


def as_date(value):
    if not value:
        return False
    if isinstance(value, datetime.datetime):
        return value.date()
    return value


def week_start(day):
    return day - datetime.timedelta(days=day.weekday())


def location_maps(env, company):
    """Warehouse and usage of every location the company can move stock through."""
    rows = env['stock.location'].with_context(active_test=False).search_read(
        ['|', ('company_id', '=', company.id), ('company_id', '=', False)],
        ['warehouse_id', 'usage'])
    loc_wh = {}
    usage = {}
    for row in rows:
        usage[row['id']] = row['usage']
        if row['warehouse_id'] and row['usage'] in ('internal', 'transit'):
            loc_wh[row['id']] = row['warehouse_id'][0]
    return loc_wh, usage


def read_products(env, company, product_ids):
    """Storable variants with cost, sales price and category. Prices and categories
    are read on the templates, which is much quicker than through the variants."""
    Product = env['product.product'].with_company(company)
    domain = [('is_storable', '=', True), '|', ('company_id', '=', company.id),
              ('company_id', '=', False)]
    if product_ids is not None:
        domain = [('id', 'in', product_ids)] + domain
    rows = Product.search_read(domain, ['product_tmpl_id', 'standard_price', 'uom_id'])
    template_ids = []
    seen = {}
    for row in rows:
        tmpl = row['product_tmpl_id'][0]
        if tmpl not in seen:
            seen[tmpl] = True
            template_ids.append(tmpl)
    templates = {}
    for tmpl in env['product.template'].with_company(company).search_read(
            [('id', 'in', template_ids)], ['list_price', 'categ_id']):
        templates[tmpl['id']] = tmpl
    products = {}
    for row in rows:
        tmpl = templates.get(row['product_tmpl_id'][0]) or {}
        row['list_price'] = tmpl.get('list_price') or 0.0
        row['categ_id'] = tmpl.get('categ_id') or False
        products[row['id']] = row
    return products


def bucket(store, key):
    entry = store.get(key)
    if entry is None:
        entry = {
            'on_hand': 0.0, 'reserved': 0.0, 'events': [], 'late_in': 0, 'late_out': 0,
            'days': {}, 'returned': 0.0, 'last_out': False, 'rules': [],
        }
        store[key] = entry
    return entry


def collect(env, company, settings, products, loc_wh, usage, today, restricted):
    """Gather stock, planned documents, demand and rules per (product, warehouse).

    Warehouse 0 stands for all warehouses of the company; moves between two of
    its warehouses do not count there, the same way Odoo counts them."""
    store = {}
    Quant = env['stock.quant']
    Move = env['stock.move']
    cid = company.id
    only = [('product_id', 'in', list(products))] if restricted else []
    quant_groups = Quant._read_group(
        only + [('company_id', '=', cid), ('location_id.usage', 'in', ['internal', 'transit'])],
        ['product_id', 'location_id'], ['quantity:sum', 'reserved_quantity:sum'])
    for product, location, qty, reserved in quant_groups:
        if product.id not in products:
            continue
        wh = loc_wh.get(location.id)
        if not wh:
            continue
        for key in ((product.id, wh), (product.id, 0)):
            entry = bucket(store, key)
            entry['on_hand'] += qty or 0.0
            entry['reserved'] += reserved or 0.0

    states = list(PLANNED_STATES)
    if settings['forecast_include_draft']:
        states.append('draft')
    planned = Move._read_group(
        only + [('company_id', '=', cid), ('state', 'in', states), ('product_qty', '!=', 0),
         ('product_id.is_storable', '=', True)],
        ['product_id', 'location_id', 'location_dest_id', 'date:day'],
        ['product_qty:sum', '__count'])
    for product, src, dst, day, qty, count in planned:
        if product.id not in products:
            continue
        src_wh = loc_wh.get(src.id)
        dst_wh = loc_wh.get(dst.id)
        if src_wh == dst_wh:
            continue
        day = as_date(day) or today
        late = day < today
        if dst_wh:
            for key in ((product.id, dst_wh),) + (((product.id, 0),) if not src_wh else ()):
                entry = bucket(store, key)
                entry['events'].append((day, qty))
                if late:
                    entry['late_in'] += count
        if src_wh:
            for key in ((product.id, src_wh),) + (((product.id, 0),) if not dst_wh else ()):
                entry = bucket(store, key)
                entry['events'].append((day, -qty))
                if late:
                    entry['late_out'] += count

    history = settings['forecast_history_days']
    since = datetime.datetime.combine(
        today - datetime.timedelta(days=max(history, 91) - 1), datetime.time.min)
    done = Move._read_group(
        only + [('company_id', '=', cid), ('state', '=', 'done'), ('date', '>=', since),
         ('product_id.is_storable', '=', True)],
        ['product_id', 'location_id', 'location_dest_id', 'date:day'], ['product_qty:sum'])
    for product, src, dst, day, qty in done:
        if product.id not in products:
            continue
        src_wh = loc_wh.get(src.id)
        dst_wh = loc_wh.get(dst.id)
        day = as_date(day)
        if src_wh and not dst_wh and usage.get(dst.id) in CONSUMING:
            for key in ((product.id, src_wh), (product.id, 0)):
                days = bucket(store, key)['days']
                days[day] = days.get(day, 0.0) + qty
        elif dst_wh and not src_wh and usage.get(src.id) == 'customer':
            for key in ((product.id, dst_wh), (product.id, 0)):
                days = bucket(store, key)['days']
                days[day] = days.get(day, 0.0) - qty

    last_out = Move._read_group(
        only + [('company_id', '=', cid), ('state', '=', 'done'),
         ('location_dest_id.usage', 'in', list(CONSUMING)),
         ('product_id.is_storable', '=', True)],
        ['product_id', 'location_id'], ['date:max'])
    for product, src, last in last_out:
        wh = loc_wh.get(src.id)
        if product.id not in products or not wh:
            continue
        for key in ((product.id, wh), (product.id, 0)):
            entry = store.get(key)
            if entry is not None and (not entry['last_out'] or last > entry['last_out']):
                entry['last_out'] = last

    rules = env['stock.warehouse.orderpoint'].search_read(
        [('company_id', '=', cid), ('product_id', 'in', list(products)), ('warehouse_id', '!=', False)],
        ['product_id', 'warehouse_id', 'product_min_qty', 'product_max_qty',
         'qty_to_order_computed', 'qty_to_order_manual', 'lead_days'])
    for rule in rules:
        pid = rule['product_id'][0]
        for key in ((pid, rule['warehouse_id'][0]), (pid, 0)):
            bucket(store, key)['rules'].append(rule)
    return store


def read_sellers(env, company, products, today):
    """Preferred vendor per product: first valid vendor line by sequence, with its
    price per product unit in the company currency."""
    templates = []
    seen = {}
    for row in products.values():
        tmpl = row['product_tmpl_id'][0]
        if tmpl not in seen:
            seen[tmpl] = True
            templates.append(tmpl)
    rows = env['product.supplierinfo'].search_read(
        [('product_tmpl_id', 'in', templates), '|', ('company_id', '=', company.id),
         ('company_id', '=', False)],
        ['product_tmpl_id', 'product_id', 'partner_id', 'delay', 'price', 'discount', 'currency_id',
         'uom_id', 'date_start', 'date_end'],
        order='sequence, min_qty, price, id')
    by_variant = {}
    by_template = {}
    for row in rows:
        if row['date_start'] and row['date_start'] > today:
            continue
        if row['date_end'] and row['date_end'] < today:
            continue
        if row['product_id']:
            by_variant.setdefault(row['product_id'][0], row)
        else:
            by_template.setdefault(row['product_tmpl_id'][0], row)
    rates = {}
    ratios = {}
    sellers = {}
    for pid, product in products.items():
        row = by_variant.get(pid) or by_template.get(product['product_tmpl_id'][0])
        if not row:
            continue
        price = (row['price'] or 0.0) * (1 - (row['discount'] or 0.0) / 100.0)
        currency = row['currency_id'] and row['currency_id'][0]
        if currency and currency != company.currency_id.id:
            if currency not in rates:
                rates[currency] = env['res.currency'].browse(currency)._convert(
                    1.0, company.currency_id, company, today, round=False)
            price = price * rates[currency]
        seller_uom = row['uom_id'] and row['uom_id'][0]
        product_uom = product['uom_id'] and product['uom_id'][0]
        if seller_uom and product_uom and seller_uom != product_uom:
            key = (seller_uom, product_uom)
            if key not in ratios:
                ratios[key] = env['uom.uom'].browse(seller_uom)._compute_price(
                    1.0, env['uom.uom'].browse(product_uom))
            price = price * ratios[key]
        sellers[pid] = {'partner_id': row['partner_id'], 'delay': row['delay'], 'price': price}
    return sellers


def compute_line(entry, product, seller, settings, z, today):
    history = settings['forecast_history_days']
    cost = product['standard_price'] or 0.0
    price = product['list_price'] or 0.0
    on_hand = entry['on_hand']
    events = sorted(entry['events'], key=lambda e: e[0])
    incoming = 0.0
    outgoing = 0.0
    for day, qty in events:
        if qty > 0:
            incoming += qty
        else:
            outgoing -= qty
    forecast = on_hand + incoming - outgoing

    # demand: net quantity delivered per day and per week over the history
    start = today - datetime.timedelta(days=history - 1)
    half = today - datetime.timedelta(days=history // 2)
    start_30 = today - datetime.timedelta(days=29)
    weeks = {}
    first_week = week_start(start)
    cursor = first_week
    while cursor <= today:
        weeks[cursor] = 0.0
        cursor = cursor + datetime.timedelta(days=7)
    shipped = 0.0
    recent = 0.0
    demand_30 = 0.0
    returned = 0.0
    for day, qty in entry['days'].items():
        if day >= start_30:
            demand_30 += qty
        if day < start:
            continue
        shipped += qty
        if qty < 0:
            returned -= qty
        if day >= half:
            recent += qty
        wk = week_start(day)
        if wk in weeks:
            weeks[wk] += qty
    shipped = max(shipped, 0.0)
    demand_30 = max(demand_30, 0.0)
    older = shipped - recent
    if older > 0:
        trend = (recent - older) / older * 100.0
    else:
        trend = 100.0 if recent > 0 else 0.0
    daily = shipped / history
    series = []
    for wk in sorted(weeks):
        series.append(max(weeks[wk], 0.0))
    mean = 0.0
    sd = 0.0
    if series:
        mean = sum(series) / len(series)
        var = 0.0
        for value in series:
            var += (value - mean) ** 2
        sd = (var / len(series)) ** 0.5
    cv = sd / mean if mean > 0 else -1.0

    rules = entry['rules']
    min_qty = 0.0
    max_qty = 0.0
    to_order = 0.0
    lead = 0.0
    for rule in rules:
        min_qty += rule['product_min_qty'] or 0.0
        max_qty += rule['product_max_qty'] or 0.0
        to_order += rule['qty_to_order_manual'] or rule['qty_to_order_computed'] or 0.0
        lead = max(lead, rule['lead_days'] or 0.0)
    if not lead:
        lead = float((seller and seller['delay']) or settings['forecast_default_lead'] or 0)
    safety = z * (sd / 7 ** 0.5) * max(lead, 1.0) ** 0.5 if daily > 0 else 0.0
    reorder_point = daily * lead + safety
    holding = cost * settings['forecast_holding_rate'] / 100.0
    yearly = daily * 365
    if yearly > 0 and holding > 0:
        eoq = (2 * yearly * settings['forecast_order_cost'] / holding) ** 0.5
    else:
        eoq = daily * 30
    if rules:
        suggested = max(to_order, 0.0)
    elif daily > 0 and forecast <= reorder_point:
        suggested = float(int(max(reorder_point + eoq - forecast, 0.0) + 0.999999))
    else:
        suggested = 0.0
    unit_buy = (seller and seller['price']) or cost

    # projected balance through the planned documents
    balance = on_hand
    lowest = on_hand
    stockout = today if on_hand < 0 else False
    for day, qty in events:
        balance += qty
        if balance < lowest:
            lowest = balance
        if balance < 0 and not stockout:
            stockout = max(day, today)
    out_now = on_hand <= 0 and (daily > 0 or outgoing > 0)
    if out_now:
        # nothing on hand while there is demand: out today, whatever comes later
        stockout = today
    if not stockout and daily > 0:
        stockout = today + datetime.timedelta(days=max(int(forecast / daily), 0))
    if out_now:
        cover = 0.0
    else:
        cover = max(forecast, 0.0) / daily if daily > 0 else NO_DEMAND_COVER
    order_by = stockout - datetime.timedelta(days=int(lead)) if stockout else False

    last_out = as_date(entry['last_out'])
    idle = (today - last_out).days if last_out else -1
    dead = on_hand > 0 and (idle < 0 or idle >= settings['forecast_dead_days'])
    target = max_qty if rules and max_qty else reorder_point + eoq
    if daily > 0:
        # overstock days of 0 switch the check off; a rule maximum still counts
        days_limit = settings['forecast_overstock_days']
        if days_limit:
            limit = max(target, daily * days_limit)
        elif rules and max_qty:
            limit = max_qty
        else:
            limit = -1.0
        excess = max(forecast - limit, 0.0) if limit >= 0 else 0.0
    elif dead:
        excess = max(on_hand, 0.0)
    elif rules and max_qty and forecast > max_qty:
        excess = forecast - max_qty
    else:
        excess = 0.0

    if out_now:
        status = 'out'
    elif forecast < 0 or (stockout and stockout <= today + datetime.timedelta(days=int(lead))):
        status = 'critical'
    elif (rules and to_order > 0) or (not rules and daily > 0 and forecast <= reorder_point):
        status = 'reorder'
    elif daily > 0 and cover < lead + settings['forecast_soon_days']:
        status = 'soon'
    elif dead:
        status = 'dead'
    elif daily <= 0 and excess > 0:
        status = 'overstock'
    elif daily <= 0:
        status = 'nodemand'
    elif excess > 0:
        status = 'overstock'
    else:
        status = 'ok'

    return {
        'status_sequence': STATUS_ORDER.get(status, 99),
        'on_hand': on_hand,
        'reserved': entry['reserved'],
        'free_qty': on_hand - entry['reserved'],
        'incoming': incoming,
        'outgoing': outgoing,
        'forecast': forecast,
        'lowest': lowest,
        'late_in': entry['late_in'],
        'late_out': entry['late_out'],
        'unit_cost': cost,
        'list_price': price,
        'stock_value': max(on_hand, 0.0) * cost,
        'sales_value': max(on_hand, 0.0) * price,
        'demand_qty': shipped,
        'demand_30': demand_30,
        'returned_qty': returned,
        'daily_demand': daily,
        'weekly_mean': mean,
        'variability': cv if cv >= 0 else 0.0,
        'trend': trend,
        'lead_days': lead,
        'safety_stock': safety,
        'reorder_point': reorder_point,
        'order_qty': eoq,
        'min_qty': min_qty,
        'max_qty': max_qty,
        'rule_count': len(rules),
        'has_rule': bool(rules),
        'qty_to_order': to_order,
        'suggested_qty': suggested,
        'suggested_value': suggested * unit_buy,
        'days_cover': min(cover, NO_DEMAND_COVER),
        'stockout_date': stockout,
        'order_by_date': order_by,
        'last_out_date': last_out,
        'idle_days': idle,
        'excess_qty': excess,
        'excess_value': excess * cost,
        'consumption_value': shipped * cost,
        'yearly_value': shipped * cost * 365.0 / history,
        'status': status,
        '_buy': unit_buy,
        'vendor_id': seller['partner_id'][0] if seller else False,
        '_cv': cv,
        '_events': events,
    }


def classify(lines, settings):
    """ABC by consumption value and XYZ by weekly variation, within one warehouse scope."""
    ranked = []
    total = 0.0
    for line in lines:
        if line['consumption_value'] > 0:
            ranked.append(line)
            total += line['consumption_value']
    ranked.sort(key=lambda l: -l['consumption_value'])
    cumulative = 0.0
    for line in ranked:
        before = cumulative / total * 100.0 if total else 0.0
        cumulative += line['consumption_value']
        if before < settings['forecast_abc_a']:
            line['abc'] = 'A'
        elif before < settings['forecast_abc_b']:
            line['abc'] = 'B'
        else:
            line['abc'] = 'C'
    for line in lines:
        if not line.get('abc'):
            line['abc'] = 'C'
        cv = line['_cv']
        if cv < 0:
            line['xyz'] = 'Z'
        elif cv <= settings['forecast_xyz_x']:
            line['xyz'] = 'X'
        elif cv <= settings['forecast_xyz_y']:
            line['xyz'] = 'Y'
        else:
            line['xyz'] = 'Z'
        line['abc_xyz'] = line['abc'] + line['xyz']


def projection(lines, today):
    """Stock value, receipts, deliveries and new shortages for the next weeks."""
    first = week_start(today)
    weeks = []
    i = 0
    while i < HORIZON_WEEKS:
        start = first + datetime.timedelta(days=7 * i)
        weeks.append({'start': str(start), 'value': 0.0, 'in_value': 0.0, 'out_value': 0.0,
                      'shortages': 0})
        i += 1
    for line in lines:
        cost = line['unit_cost']
        running = line['on_hand']
        short = running < 0
        events = line['_events']
        index = 0
        w = 0
        while w < HORIZON_WEEKS:
            end = first + datetime.timedelta(days=7 * (w + 1))
            week = weeks[w]
            while index < len(events) and (events[index][0] < end or w == HORIZON_WEEKS - 1):
                qty = events[index][1]
                running += qty
                if qty > 0:
                    week['in_value'] += qty * cost
                else:
                    week['out_value'] -= qty * cost
                index += 1
            week['value'] += max(running, 0.0) * cost
            if running < 0 and not short:
                short = True
                week['shortages'] += 1
            w += 1
    return weeks


def compute_scopes(env, company, settings, product_ids, today):
    """Planning lines per warehouse scope (0 = all warehouses), kept in memory."""
    z = z_score(settings['forecast_service_level'])
    loc_wh, usage = location_maps(env, company)
    products = read_products(env, company, product_ids)
    if not products:
        return {}
    store = collect(env, company, settings, products, loc_wh, usage, today, product_ids is not None)
    sellers = read_sellers(env, company, products, today)
    scopes = {}
    for key, entry in store.items():
        pid = key[0]
        wh = key[1]
        if not (entry['on_hand'] or entry['events'] or entry['days'] or entry['rules']
                or entry['reserved']):
            continue
        product = products[pid]
        line = compute_line(entry, product, sellers.get(pid), settings, z, today)
        line['product_id'] = pid
        line['product_tmpl_id'] = product['product_tmpl_id'][0]
        line['categ_id'] = product['categ_id'] and product['categ_id'][0]
        line['warehouse_id'] = wh or False
        scopes.setdefault(wh, []).append(line)
    for lines in scopes.values():
        classify(lines, settings)
    return scopes


def company_env(env, company):
    return env(context=dict(env.context, active_test=True, allowed_company_ids=[company.id]))


def refresh_company(env, company, prefix, line_model, snapshot_model, fields_prefix, bulk):
    """Rebuild the planning lines and snapshots of one company.

    bulk, when given, is the line model with quicker ways to delete and insert
    many lines than unlink() and create().
    With a single warehouse its lines equal the company lines, so only the
    company lines are kept."""
    started = datetime.datetime.now()
    env = company_env(env, company)
    company = company.with_env(env)
    settings = engine_settings(company, prefix)
    today = datetime.date.today()
    scopes = compute_scopes(env, company, settings, None, today)
    now = datetime.datetime.now()
    Line = env[line_model].sudo()
    Snapshot = env[snapshot_model].sudo()
    F = fields_prefix
    if bulk is not None:
        bulk._prisma_bulk_delete(company.id)
    else:
        Line.search([(F + 'company_id', '=', company.id)]).unlink()
    Snapshot.search([(F + 'company_id', '=', company.id)]).unlink()
    count = 0
    snapshots = []
    warehouse_count = env['stock.warehouse'].search_count([('company_id', '=', company.id)])
    for wh, lines in scopes.items():
        if wh and warehouse_count == 1 and 0 in scopes:
            continue
        snapshots.append({
            F + 'company_id': company.id,
            F + 'warehouse_id': wh or False,
            F + 'data': json_text(projection(lines, today)),
            F + 'line_count': len(lines),
            F + 'refreshed_on': now,
        })
        batch = []
        for line in lines:
            vals = {F + 'company_id': company.id, F + 'currency_id': company.currency_id.id,
                    F + 'refreshed_on': now}
            for name, value in line.items():
                if name[0] != '_':
                    vals[F + name] = value
            batch.append(vals)
            if len(batch) >= BATCH:
                if bulk is not None:
                    bulk._prisma_bulk_create(batch)
                else:
                    Line.create(batch)
                count += len(batch)
                batch = []
        if batch:
            if bulk is not None:
                bulk._prisma_bulk_create(batch)
            else:
                Line.create(batch)
            count += len(batch)
    if not snapshots:
        snapshots.append({F + 'company_id': company.id, F + 'warehouse_id': False,
                          F + 'data': '[]', F + 'line_count': 0, F + 'refreshed_on': now})
    seconds = (datetime.datetime.now() - started).total_seconds()
    for vals in snapshots:
        vals[F + 'duration'] = seconds
    Snapshot.create(snapshots)
    update_orderpoints(env, company, scopes, prefix, None)
    return count


def json_text(weeks):
    parts = []
    for week in weeks:
        parts.append('{"start": "%s", "value": %.2f, "in_value": %.2f, "out_value": %.2f, "shortages": %d}' % (
            week['start'], week['value'], week['in_value'], week['out_value'], week['shortages']))
    return '[' + ', '.join(parts) + ']'


def refresh_orderpoints(env, company, prefix, orderpoint_ids):
    """Refresh the Replenishment columns of some rules of one company only."""
    env = company_env(env, company)
    company = company.with_env(env)
    settings = engine_settings(company, prefix)
    today = datetime.date.today()
    rules = env['stock.warehouse.orderpoint'].sudo().browse(orderpoint_ids)
    product_ids = list(set(rules.mapped('product_id').ids))
    scopes = compute_scopes(env, company, settings, product_ids, today)
    update_orderpoints(env, company, scopes, prefix, orderpoint_ids)


STATUS_FOR_RULE = {
    'out': 'critical', 'critical': 'critical', 'reorder': 'order', 'soon': 'soon',
    'ok': 'ok', 'overstock': 'overstock', 'dead': 'nodemand', 'nodemand': 'nodemand',
}


def update_orderpoints(env, company, scopes, prefix, orderpoint_ids):
    """Write the forecast columns of the reordering rules from the warehouse lines.
    Only rules whose figures changed are written."""
    by_key = {}
    for wh, lines in scopes.items():
        if wh:
            for line in lines:
                by_key[(line['product_id'], wh)] = line
    Orderpoint = env['stock.warehouse.orderpoint'].sudo()
    domain = [('company_id', '=', company.id), ('warehouse_id', '!=', False)]
    if orderpoint_ids is not None:
        domain.append(('id', 'in', orderpoint_ids))
    P = prefix
    names = ['daily_demand', 'demand_30', 'days_cover', 'stockout_date', 'status', 'vendor_id',
             'unit_cost', 'order_value', 'late_receipts']
    read_fields = ['product_id', 'warehouse_id', 'qty_to_order_computed', 'qty_to_order_manual']
    for name in names:
        read_fields.append(P + name)
    now = datetime.datetime.now()
    for rule in Orderpoint.search_read(domain, read_fields):
        line = by_key.get((rule['product_id'][0], rule['warehouse_id'][0]))
        to_order = rule['qty_to_order_manual'] or rule['qty_to_order_computed'] or 0.0
        if line:
            status = STATUS_FOR_RULE[line['status']]
            if status == 'order' and to_order <= 0:
                status = 'soon' if line['days_cover'] < line['lead_days'] + 7 else 'ok'
            elif status in ('ok', 'soon', 'overstock', 'nodemand') and to_order > 0:
                status = 'order'
            new = {
                'daily_demand': round(line['daily_demand'], 4),
                'demand_30': round(line['demand_30'], 4),
                'days_cover': round(line['days_cover'], 1),
                'stockout_date': line['stockout_date'] or False,
                'status': status,
                'vendor_id': line['vendor_id'] or False,
                'unit_cost': round(line['_buy'], 4),
                'order_value': round(line['_buy'] * max(to_order, 0.0), 2),
                'late_receipts': line['late_in'],
            }
        else:
            new = {'daily_demand': 0.0, 'demand_30': 0.0, 'days_cover': NO_DEMAND_COVER,
                   'stockout_date': False, 'status': 'order' if to_order > 0 else 'nodemand',
                   'vendor_id': False, 'unit_cost': 0.0, 'order_value': 0.0, 'late_receipts': 0}
        changes = {}
        for name, value in new.items():
            old = rule[P + name]
            if isinstance(old, (list, tuple)):
                old = old[0]
            if isinstance(value, float) and isinstance(old, float):
                if abs(old - value) > 0.0001:
                    changes[P + name] = value
            elif (old or False) != (value or False):
                changes[P + name] = value
        if changes:
            changes[P + 'refreshed_on'] = now
            Orderpoint.browse(rule['id']).write(changes)
