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

Usage
=====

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
