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

Inventory, Reporting, Stock Forecast shows every stored product at once. Pick
a warehouse, a product category and the sales period at the top.

* Figures: stock value, out of stock, critical, below reorder point, running
  out soon, value to order, late receipts and deliveries, overstock value,
  dead stock value, turnover per year and days of inventory, products without
  a reordering rule and the service level target. Click a figure to filter the
  product list.
* Stock value in the next 12 weeks with planned receipts and deliveries. Click
  a week to list the products that run out in it.
* Products by status, products going short per week, ABC and XYZ classes and
  sales at cost per week. Every row, bar and cell can be clicked.
* Running out next, late receipts, products without a reordering rule (with
  suggested minimum and maximum and a Create rule button), categories and top
  products by sales.
* Products: on hand, free, incoming, outgoing, forecast, per day, days of
  stock, stockout date, safety stock, reorder point, order quantity, quantity
  to order, stock value and status. Sort by any column, search, open as a list
  or export. Click a product to open its Forecasted screen.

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
