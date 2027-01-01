=====================
Stock Forecast Online
=====================

Odoo's Forecasted report and Replenishment screen made clearer: stockout date,
days of stock, projected stock chart, demand history and what to order.

Edition
=======

* Stock Forecast Planner: Odoo.sh and On Premise.
* Stock Forecast Online: the same screens built only from data, for Odoo Online.

Install only one edition in a database.

Installation
============

1. Copy the module to your addons path, add it to your Odoo.sh branch, or import the zip.
2. Update the apps list.
3. Install Stock Forecast Online. Inventory and Automation Rules are installed with it.

On Odoo Online use Apps, Import Module with the zip, or install from the store.

The Forecasted button on products, variants, reordering rules and documents now
opens the new screen. Classic View on the screen opens Odoo's own report and New
View brings you back.

Configuration
=============

Inventory, Configuration, Settings, block Forecast and replenishment:

* Open the New Forecast Screen: switch the new screen on or off.
* Default range: 30, 90, 180 or 365 days for the chart.
* Demand history: past days used for the average daily demand.
* Status thresholds: safety days for Running out soon, days for Overstock.
* Count Quotations and RFQs: include draft transfers in the projection.
* Show Values: show stock and order values.
* Refresh When Opened: recalculate the Replenishment figures when it opens.

Inventory, Configuration, Settings, block Stock planning:

* Service level and default lead time (safety stock and reorder point).
* Cost per order and holding cost per year (order quantity).
* Class A and B limits, class X and Y limits.
* Dead stock after a number of days.

Usage
=====

Stock Forecast dashboard
------------------------

Inventory, Reporting, Stock Forecast. It looks like the dashboards of Odoo's
Dashboards app: score cards at the top, then charts and top lists. Choose one,
several or all warehouses and a product category at the top.

* Score cards: stock value, value to order, out of stock, critical, below
  reorder point, running out soon, late receipts, late deliveries, overstock,
  dead stock, turnover per year and products without a reordering rule.
* Charts: stock value in the next 12 weeks with planned receipts and
  deliveries, products by status, products running out per week, units
  delivered per week and the ABC and XYZ grid.
* Top lists: products to order, products running out first, largest
  overstock, dead stock, vendors to order from, late receipts, stock value by
  category and warehouses.

Every card, bar, slice, cell and row opens the standard Odoo screen behind
it: the Stock Planning list, the transfers, the stock moves or the product's
Forecasted screen. A warehouse row or an ABC letter filters the whole
dashboard.

Figures and speed. The figures are worked out on the server with grouped
database queries and kept as one planning line per product and warehouse, so
the dashboard opens quickly with tens of thousands of products. They are
refreshed every hour by a scheduled action, when you click Refresh and, with
Refresh When Opened in Settings, when the dashboard opens with figures older
than an hour. With more than 4,000 stored products, Refresh hands the work to
the scheduled action and the dashboard updates by itself when it is done. The time of the figures shows at the top right.

Stock Planning
--------------

Inventory, Reporting, Stock Planning is the list of planning lines: status,
class, on hand, incoming, outgoing, forecast, demand per day, days of stock,
run out date, order by date, safety stock, reorder point, order quantity,
suggested order and its value, stock value and vendor. Use the filters (needs
action, to order, late receipts, class A and more), group by status,
warehouse, category, vendor or class, and switch to pivot or graph. Each line
has Forecast and Replenish buttons and a form with every figure.

The line without a warehouse adds up all warehouses of the company, the same
way Odoo counts them: transfers between two of its warehouses are left out.
With a single warehouse only these lines are kept.

How the figures are worked out:

* ABC: products ranked by sales at cost; class A makes up the first 80
  percent, B up to 95 percent, C the rest.
* XYZ: steadiness of weekly sales (coefficient of variation): X up to 0.5, Y
  up to 1, Z above.
* Safety stock = service factor × weekly variation ÷ √7 × √lead time.
* Reorder point = daily demand × lead time + safety stock.
* Order quantity = √(2 × yearly demand × cost per order ÷ yearly holding cost
  per unit).
* Dead stock: in stock but not delivered for the dead stock days.
* Turnover = sales at cost per year ÷ stock value.

Forecasted screen
-----------------

* Header with the product, its status, warehouse and daily demand.
* Key figures: on hand, free to use, incoming, outgoing, forecast, stockout
  date, next receipt and lead time. Click Incoming or Outgoing to filter the
  timeline, On Hand to see the stock by location.
* Projected stock chart with minimum, maximum, today, lead time and stockout
  markers. Demand trend adds a line for continued demand.
* Days of stock and the reordering rule with Order now, Snooze and Open rules.
* Timeline with running balance. Filters: In, Out, Late, Short. Click a line to
  open its document. The Reservations tab keeps Odoo's reserve buttons.
* Demand chart with 30, 90, 180 or 365 days of history and the stock in every
  warehouse.

Replenishment
-------------

Inventory, Operations, Replenishment shows an overview above the list: a health
bar of all rules, tiles for Critical, Order now, Running out soon, Late receipts
and Overstock (click to filter) and the value to order. New columns: Status,
Days, Runs Out, Value, plus optional Per Day, Sold 30 Days, Late Receipts and
Vendor. Group by Status or Vendor. Refresh recalculates the figures, which are
also refreshed every hour.

Status rules
------------

* Critical: forecast below zero, or stock runs out before the lead time ends.
* Order now: the reordering rule asks for a quantity.
* Running out soon: stock lasts less than lead time plus safety days.
* Overstock: stock lasts longer than the overstock days, or above the maximum
  when there is no demand.
* No demand: nothing shipped during the history period.
* Covered: everything else.

Support
=======

Prisma Consulting, ceo@prismaconsults.com, https://www.prismaconsults.com
