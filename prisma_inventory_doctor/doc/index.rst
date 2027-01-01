================
Inventory Doctor
================

Inventory Doctor finds what is wrong with your inventory, explains why and cures it in one click.

.. contents:: On this page
   :local:
   :depth: 2

1. What Inventory Doctor does
=============================

Inventory Doctor examines your inventory the way a doctor examines a patient. It looks at every open transfer, every stock record, every stored product, lots and expiry dates, counts, purchase, sales, manufacturing and repair orders, the stock valuation and the warehouse setup. What it finds becomes a list of problems in the order you should work on them, each with its cause, what it holds up, the money at stake and a cure.

The Doctor does not list the same thing twice. Ten deliveries waiting for the same product are one problem. When one problem causes others, for example a receipt that cannot be validated because lot numbers are missing, which leaves fifteen deliveries without stock, the list shows the receipt as the cause and the deliveries under it. Cure the cause and the rest goes away.

Most cures take one click and use Odoo's own tools: Check Availability, Request a Count, the replenishment that creates purchase or manufacturing orders, the Generate button for lot numbers, Odoo's reservation and stock record cleaning. Every cure that changes something is recorded with the user, the date and the result.

What is new in version 4.0
--------------------------

* A menu of three entries: Problems, Examine and Settings.
* Problems ordered by urgency: stops work now, orders at risk, stock or value is wrong, money tied up, tidy up.
* Causes linked to what they cause, with what each cause holds up and the money at stake, counted once per product.
* Fourteen new cures that change data and a Cure button that treats every record of a problem at once.
* Problems that come back after being solved are counted, with advice to keep them away.
* Examine: the whole inventory, a product, a transfer, how a product is supplied or a location.
* New checks: Make to Order lines waiting while stock is free, ready transfers left open, transfers planned after the promised date, stock stuck in transit and partner locations typed as stock.
* The vital signs page opens at once: its figures are saved by the scan instead of computed on every visit.
* Problems that concern many products, such as slow moving stock, are one line for all of them.

2. Requirements and installation
================================

.. list-table::
   :header-rows: 1

   * - Item
     - Details
   * - Odoo version
     - 20.0
   * - Editions
     - Community and Enterprise
   * - Hosting
     - Odoo.sh and On Premise. It contains Python code, so it does not install on Odoo Online.
   * - Depends on
     - Inventory. Inventory Valuation, Purchase, Sales, Manufacturing, Repair, Expiry, Landed Costs, Quality, Delivery and Automation Rules are used when installed.
   * - Technical name
     - prisma_inventory_doctor
   * - Licence
     - OPL 1

Odoo.sh
-------

1. Add the folder prisma_inventory_doctor to your repository branch for Odoo 20. Upload the folder, not the zip.
2. Push the branch and wait for the build.
3. In Odoo open Apps, remove the Apps filter, search for Inventory Doctor and click Activate.

On Premise
----------

1. Copy the folder prisma_inventory_doctor into one of your addons folders.
2. Restart the Odoo service.
3. Open Apps, click Update Apps List, search for Inventory Doctor and click Activate.

Upgrading from an earlier version
---------------------------------

Replace the folder with the new version, restart Odoo and click Upgrade on the app. Switched off checks, changed severities, cure permissions, settings and sales channels are kept. The old menus by area are replaced by the three new entries and each check gets its urgency the first time. Then open Examine, The whole inventory and press Scan everything now or wait for the next hourly scan.

Removing
--------

Uninstalling removes all of its tables and the fields it added to transfers and products. Transfers, stock and the documents its cures created stay in Odoo.

3. Access rights
================

Inventory Doctor uses the Inventory groups you already have. Who may use each cure can be changed per cure.

.. list-table::
   :header-rows: 1

   * - Group
     - What they can do
   * - Inventory User
     - Problems and Examine. Diagnose transfers, use the cures open to users (check availability, reserve again, request a count, generate lot numbers and others), ignore single records.
   * - Inventory Administrator
     - All of the above, plus cures that order, change reservations, settings or locations, ignoring whole problems, Scan everything now and the Settings entry.
   * - Settings (Administration)
     - Also the general scan, alert and limit settings in Inventory settings.

4. How the Doctor works
=======================

Every problem goes through the same steps as a visit to a doctor.

.. list-table::
   :header-rows: 1

   * - Step
     - What the Doctor does
   * - Symptom
     - A check finds something wrong on a record: a delivery not reserved, a count that keeps correcting a product, a receipt without lot numbers.
   * - Diagnosis
     - It groups records that share the symptom, reads the Odoo rule behind it and links it to the deeper cause that explains it.
   * - Prognosis
     - It says what Odoo will do if nothing changes, what the problem holds up and what is at stake.
   * - Treatment
     - It offers the cure, applies it on request and records it.
   * - Follow up
     - The next scan checks again. A problem that is gone is solved; one that comes back is counted, with advice to keep it away.

Urgency
-------

Problems are ordered by urgency first, then by the money at stake.

.. list-table::
   :header-rows: 1

   * - Urgency
     - Meaning
     - Examples
   * - Stops work now
     - Odoo refuses to go on until it is solved.
     - Lot numbers missing, reserved quantity does not match, quality checks to do
   * - Orders at risk
     - Customers, production or receipts will be short or late.
     - Not reserved, short for confirmed orders, Odoo could not replenish it
   * - Stock or value is wrong
     - The records say something the shelf or the ledger does not.
     - Negative stock, counts that keep correcting, stock valued at zero
   * - Money tied up
     - Stock that sits, expires or exceeds what is needed.
     - Dead and slow stock, expired lots
   * - Tidy up
     - Settings and habits that cause problems later.
     - Drafts left behind, operation types that ignore lots

Administrators can change the urgency of any check in Settings.

Causes before symptoms
----------------------

A problem is linked to the deepest cause that explains it. The rules follow how Odoo works:

* A transfer waiting for a receipt or an earlier step that cannot be validated is explained by what blocks that receipt. This works across products: a receipt blocked by one product's lot numbers explains the deliveries of every product on that receipt.
* Deliveries, manufacturing components and repair parts that cannot be reserved are explained by a shortage of the product, the shortage by a manual reordering rule nobody ordered and all of them by Odoo's own replenishment error when the scheduler could not order the product.
* A reservation the shelf cannot cover is explained by stored reservations that do not match their lines.

The Problems list shows causes only by default (the Causes only filter). Remove the filter to see every problem. A cause carries the Root cause badge and lists what it causes; a symptom says which problem causes it.

What is at stake
----------------

At stake is the value, at product cost, of the quantity concerned: missing for orders, wrong in the records or sitting in stock. For a cause it includes the problems it causes. Short, not reserved and waiting describe the same missing units of a product, so each product is counted once, with its largest figure.

Problems that come back
-----------------------

When a solved problem appears again, Came back counts it and the advice under How to keep it away turns red. A problem that comes back is a habit or a setting, not a one time error: reservations that keep breaking point to an import or an app that writes stock directly; counts that keep correcting a product point to receipts entered with the wrong quantity, picking from the wrong bin or loss.

5. The Doctor menu
==================

The Doctor menu sits in Inventory and has three entries.

.. list-table::
   :header-rows: 1

   * - Entry
     - What it holds
   * - Problems
     - Every open problem once, causes first, with its cure.
   * - Examine
     - Look closely at the whole inventory, a product, a transfer, how a product is supplied or a location.
   * - Settings
     - What the Doctor checks and how urgent each check is, with buttons to the cures, sales channels, the cures applied, every record found and the general settings. Administrators only.

6. Problems
===========

Each line is one problem: its urgency, what it is, what it holds up, the money at stake, how many times it came back and its cure. The panel on the left filters by urgency and area. Pivot and graph views show the problems by urgency and area.

Curing from the list
--------------------

When the cure changes something, the line has a Cure button. It asks for confirmation, applies the cure to every record of the problem, checks them again and reports how many were cured. A record that cannot be cured does not stop the others; the message says why. When the cure only opens a screen (a product to correct, a request for quotation to confirm), the button is Open.

A problem
---------

Open a line to see the full examination:

.. list-table::
   :header-rows: 1

   * - Part
     - What it holds
   * - Holds up
     - The deliveries, receipts, transfers and orders this problem and the problems it causes hold up.
   * - At stake
     - The value concerned, counted once per product.
   * - What is wrong
     - The records concerned, an example and the problems this one causes.
   * - Why
     - The Odoo rule or setting behind it.
   * - If nothing is done
     - What Odoo will do as things are.
   * - What to do
     - The next step in plain words.
   * - Cure and What the cure does
     - The cure the Doctor offers and exactly what it changes.
   * - How to keep it away
     - The habit or setting that stops it from coming back.
   * - Treatment
     - The last cure applied, its result, when and by whom.

The tab Problems it causes lists the problems this cause explains. Each record lists every transfer, order or stock record with its own message, value and Cure button. History shows when it was last solved, how often it came back and every cure applied.

After a cure the Treatment line says what was done. A requested count is a treatment: the problem stays open until the count is applied in Physical Inventory and the next scan finds the stock right.

Ignoring
--------

An administrator can ignore a problem. Its records stay ignored when they come back. Reopen them from Settings, Every record found.

7. Cures
========

Each cure uses an Odoo feature, so the result is the same as if someone had done it by hand in Odoo. Cures that start a treatment, such as a count to apply or scrap orders to validate, leave the problem open until the next scan finds it solved; the Treatment line shows what was done.

.. list-table::
   :header-rows: 1

   * - Cure
     - Default group
     - Changes data
     - What it does
   * - Open the lines
     - User
     - No, opens a screen
     - Opens the detailed lines so lots, serial numbers and quantities can be entered.
   * - Open the earlier step
     - User
     - No, opens a screen
     - Opens the transfer this one waits for.
   * - Open it
     - User
     - No, opens a screen
     - Opens the order, rule, operation type or product the finding is about.
   * - Open the stock
     - User
     - No, opens a screen
     - Opens the stock records concerned, ready for counting.
   * - Request a count
     - User
     - Yes
     - Uses Odoo's Request a Count on the stock concerned: it appears in Physical Inventory for today, assigned to you. The stock changes only when the count is applied.
   * - Check availability
     - User
     - Yes
     - Reserves whatever stock is free.
   * - Clean stock records
     - Administrator
     - Yes
     - Runs Odoo's own cleaning of stock records: records of the same product, location, lot, package and owner are merged, empty records are removed. Quantities do not change.
   * - Clear the outdated count
     - User
     - Yes
     - Clears a counted quantity that later moves made wrong, so it can be counted again. The stock does not change.
   * - Reserve again
     - User
     - Yes
     - Releases the reservation of the transfer and reserves again.
   * - Order now
     - Administrator
     - Yes
     - Orders what is missing through Odoo's replenishment, with the route, vendor and quantity rules Odoo itself uses. Purchases are created as requests for quotation.
   * - Create the missing transfer
     - Administrator
     - Yes
     - Runs the routes of the confirmed sales or purchase order again, as Odoo does when an order is confirmed, so the delivery or receipt for what is still missing is created.
   * - Prepare scrap orders
     - Administrator
     - Yes
     - Creates draft scrap orders for expired stock. Nothing leaves the stock until someone validates them.
   * - Mark lines as picked
     - User
     - Yes
     - Marks every line with a quantity as picked.
   * - Ask for existing lots
     - Administrator
     - Yes
     - Ticks Use Existing lots on the operation type, so Odoo asks for lot and serial numbers.
   * - Reserve at confirmation
     - Administrator
     - Yes
     - Sets the reservation method of the operation type to At Confirmation.
   * - Use the real lead time
     - Administrator
     - Yes
     - Sets the delivery lead time on the vendor's price lines to the average time from purchase confirmation to receipt.
   * - Raise the minimum
     - Administrator
     - Yes
     - Raises the reordering rule minimum to what is used during the lead time and the maximum with it when needed.
   * - Validate the landed cost
     - Administrator
     - Yes
     - Validates the draft landed cost so the received goods carry their extra costs.
   * - Round to the unit
     - User
     - Yes
     - Rounds quantities to the precision of their unit of measure.
   * - Reserve the earlier step
     - User
     - Yes
     - Presses Check Availability on the earlier steps this transfer waits for.
   * - Use the stock on hand
     - Administrator
     - Yes
     - Unlinks a Make to Order line from the purchase or manufacturing order it waits for and reserves the free stock. The order stays open and refills the stock.
   * - Generate the numbers
     - User
     - Yes
     - On receipts that create new lots, gives the received goods lot or serial numbers from the product's own sequence, as the Generate button of the detailed operations does.
   * - Restore archived record
     - Administrator
     - Yes
     - Restores the archived product or location.
   * - Take the reservation
     - Administrator
     - Yes
     - Releases the stock held by the other transfers, reserves this one first, then reserves the others again.
   * - Take from another location
     - Administrator
     - Yes
     - Changes the source location of the line to a location where stock is free.
   * - Repair the reservation
     - Administrator
     - Yes
     - Releases stock held by closed transfers and sets reserved quantities to what open transfers really reserve.

Administrators choose in Settings, Cures who may use each cure, whether it asks for confirmation or switch it off.

8. Examine
==========

Examine looks closely at one thing. Choose what to examine, fill in the record and press Examine.

The whole inventory
-------------------

The vital signs of the inventory. At the top, the open causes by urgency with the money at stake; click one to open those problems. Below, the measures stock control uses, grouped by the question they answer, with the value now, the value seven days ago and the target. Red misses the target, orange needs a look, green is on target. The causes to work on first and the stock value by movement close the page. An administrator can press Scan everything now.

.. list-table::
   :header-rows: 1

   * - Question
     - Measure
     - How it is computed
   * - Are the records right?
     - Inventory accuracy
     - Recounts in the period that matched the system. The first count of a product only sets its opening stock and is left out. Target 97%.
   * -  
     - Stock lost in counts, Scrap
     - Stock removed by counts and scrapped, in the period, at cost.
   * -  
     - Stock records that disagree
     - Records that differ from their move history, reservations that do not match, negative stock and stock on view locations.
   * - Can orders be served?
     - Order fill rate
     - Deliveries done in the period that left complete. Target 95%.
   * -  
     - On time delivery
     - Deliveries done by their deadline or scheduled date. Target 95%.
   * -  
     - Transfers that cannot be validated, that need attention
     - Open transfers with a blocker and those not reserved, waiting or late.
   * - Does stock come in on time?
     - Vendor on time
     - Receipts done by their expected date. Target 90%.
   * -  
     - Products short, products Odoo cannot replenish
     - Short for confirmed orders per warehouse; scheduler errors and rules that cannot supply.
   * - Is money tied up?
     - Stock value, turnover, days of supply
     - Value of stored products; cost of goods used in a year divided by the value; days the stock lasts at the pace of the period.
   * -  
     - Dead stock, slow moving stock
     - Value of products with no use for the dead stock period and of those lasting longer than the slow period.
   * - Is the value right?
     - Inventory value not in the accounting
     - Odoo 20's Inventory Valuation report: the Inventory app value minus the accounting balance of the valuation accounts.
   * -  
     - Products valued at zero or below
     - Stock with no cost or a negative value.

A product
---------

Everything about one product on one page: its status, its problems with their cures, on hand, free, coming in, going out and forecast quantities, stock value, movement, days of supply and ABC class, where the stock is by location, lot and package, what waits for it, what is coming and how it is replenished (reordering rules, routes and vendors). The product form has the same examination under the Doctor button and in the gear menu.

A transfer
----------

Runs every check on the transfer and opens its Doctor tab (see Transfers below).

How a product is supplied
-------------------------

Runs Odoo's own rule search for a customer order of the product in a warehouse and answers four questions: can it be served now, which steps and why, what refills the stock when it runs short and why not another route. Problems found are listed at the end: no rule into a location (the "No rule has been found" error), a chain that loops, a Buy rule without a vendor, a Manufacture rule without a bill of materials.

A location
----------

On hand, reserved, free, incoming, outgoing and forecast quantities for every product of a location and its sub locations, with the problems found. The Sales channels tab compares what each channel should publish with what it last published.

9. Transfers
============

Every transfer has a Diagnose button. A diagnosed transfer with a problem shows a banner listing what blocks it or needs attention and a Doctor tab with the status, the age, the verdict, each finding with its cure, the transfer story and Explain the route.

Reading a finding
-----------------

Click a finding to open it. It has four parts: What we see (the numbers), Why (the Odoo rule), If you validate now (what Odoo will do) and What to do. When stock cannot be reserved the finding ends with one conclusion and a table of the stock in the order Odoo reserves it (reservation date, urgency, scheduled date).

.. list-table::
   :header-rows: 1

   * - Conclusion
     - Meaning
     - Cure
   * - Free now
     - Stock is free in the source location but not reserved yet.
     - Check availability
   * - Held by a transfer behind this one
     - A later or less urgent transfer reserved first.
     - Take the reservation
   * - Held by transfers ahead
     - Earlier or more urgent transfers hold it, which is correct.
     - Take the reservation if this one must go first
   * - Free in another location
     - Odoo reserves only inside the source location.
     - Take from another location
   * - On the way
     - A receipt or earlier step covers it by the date Odoo forecasts.
     - Open the earlier step
   * - On the way, too late
     - It arrives after it is needed or the receipt is itself overdue.
     - Open the earlier step
   * - Short
     - Nothing free anywhere and nothing on the way.
     - Order now

Validation rehearsal
--------------------

When no check blocks a transfer, the Doctor can run the real validation inside a database savepoint that is always rolled back, to catch what checks cannot predict, such as an automation rule or another app that refuses. Nothing is saved and no email is sent. If an app outside Odoo changes validation, the rehearsal waits until an administrator allows that app.

10. Settings
============

Doctor, Settings lists what the Doctor checks. Switch any check off, change its urgency, its severity or its order. The buttons above the list open the cures, the sales channels, the cures applied, every record found and, for system administrators, the scan, alert and limit settings.

Scan, alerts and limits
-----------------------

Inventory, Configuration, Settings has a block named Inventory Doctor.

.. list-table::
   :header-rows: 1

   * - Setting
     - What it does
   * - Show blockers on the transfer
     - Shows the banner on transfers diagnosed with a problem.
   * - Point to Diagnose in validation errors
     - Adds a line to validation errors telling the user to click Diagnose.
   * - Test validation safely
     - Runs the validation rehearsal when no other check blocks the transfer.
   * - Late after, Very late after
     - Days after the deadline or scheduled date. Also used for ready transfers left open and stock stuck in transit.
   * - Scheduled scan, Every, Transfers per scan
     - How often transfers and stock are checked and how many transfers per run.
   * - Alerts, Alert for, Alert when nobody is responsible
     - An activity for the responsible user or one email summary per day.
   * - Operation types to skip
     - Transfers of these types are never diagnosed.
   * - Period analysed
     - Days of activity the measures look at (90 by default).
   * - Dead stock after, Slow when stock lasts
     - Days without use before stock counts as dead and days of supply from which it counts as slow (180 each).
   * - Repeated count corrections from
     - Corrections of the same product that raise a problem (2).
   * - Counts not applied after
     - Days a count may wait before it is reported.

Sales channels
--------------

A channel is any place where you publish stock. Choose the locations it sells from, the formula (free to use, on hand or forecast) and a safety buffer. If another app keeps the quantity it last sent, choose its model, product field and quantity field. When the Prisma Amazon or bol.com connector is installed, a channel is created for it.

11. Scans and speed
===================

The scheduled scan runs every hour by default. It checks open transfers (oldest first, up to the limit set), stock records, products, lots, counts, orders and setup, rebuilds the problem list and saves the vital signs. Pages read what the scan saved, so Problems, Examine and the vital signs open at once whatever the size of the database.

Odoo's own stock valuation is the heaviest part, because Odoo values FIFO and average cost products move by move. The valuation checks therefore run once a day and whenever an administrator presses Scan everything now. On a test database with 6,000 products, 154,000 stock moves and 455 open transfers, the hourly scan took about 42 seconds in the background (66 seconds when the valuation runs) and every page opened in less than a tenth of a second. Version 3.0 took 9 seconds to open its health page on the same data.

12. Troubleshooting
===================

.. list-table::
   :header-rows: 1

   * - What you see
     - What to do
   * - The Problems list is empty after installing
     - The first scan has not run yet. Open Examine, The whole inventory and press Scan everything now.
   * - A problem stays after its cure
     - Some cures start a treatment: apply the requested count in Physical Inventory, validate the prepared scrap orders, confirm the request for quotation. The next scan then solves the problem.
   * - The Cure button is missing
     - The cure only opens a screen (the button reads Open), it is switched off or your group may not use it. An administrator can change this in Settings, Cures.
   * - A problem keeps coming back
     - Read How to keep it away on the problem. The cause is a habit or setting, often an import or an app that writes stock directly.
   * - "It is not possible to unreserve more products than you have in stock"
     - Open the problem Reserved quantity does not match and apply Repair the reservation.
   * - The banner does not show
     - The transfer has not been diagnosed yet or the banner setting is off. Click Diagnose.
   * - The rehearsal was skipped
     - An app outside Odoo changes validation. Check with its author that it contacts no outside system during validation, then allow it in the settings.
   * - The valuation figures are a day old
     - They are read once a day. Press Scan everything now to read them again.

13. Reference: every check
==========================

Urgency is the default; administrators can change it. Cure is what the Doctor offers for the problem.

.. list-table::
   :header-rows: 1

   * - Check
     - Looks at
     - Urgency
     - Cure
   * - Quality checks to do (needs quality control)
     - Transfers
     - Stops work now
     - Shows what to do
   * - Carrier needs a weight (needs stock delivery)
     - Transfers
     - Stops work now
     - Shows what to do
   * - Transfer has no products
     - Transfers
     - Stops work now
     - Shows what to do
   * - No quantity entered or reserved
     - Transfers
     - Stops work now
     - Shows what to do
   * - Lot or serial number missing
     - Transfers
     - Stops work now
     - Generate the numbers (receipts) or Open the lines
   * - Serial number with more than one unit
     - Transfers
     - Stops work now
     - Shows what to do
   * - Serial number used twice
     - Transfers
     - Stops work now
     - Shows what to do
   * - Lot belongs to another product
     - Transfers
     - Stops work now
     - Shows what to do
   * - New lot not allowed here
     - Transfers
     - Stops work now
     - Shows what to do
   * - Quantity does not fit the unit
     - Transfers
     - Stops work now
     - Round to the unit
   * - View location used on a line
     - Transfers
     - Stops work now
     - Shows what to do
   * - Records from different companies
     - Transfers
     - Stops work now
     - Shows what to do
   * - Lot needed for lot valuation
     - Transfers
     - Stops work now
     - Shows what to do
   * - User cannot validate
     - Transfers
     - Stops work now
     - Shows what to do
   * - Test validation result
     - Transfers
     - Stops work now
     - Shows what to do
   * - Reserved quantity does not match
     - Stock records and quantities
     - Stops work now
     - Repair the reservation
   * - Stock on a view location
     - Stock records and quantities
     - Stops work now
     - Shows what to do
   * - Stock in the wrong company
     - Stock records and quantities
     - Stops work now
     - Shows what to do
   * - Reserved stock is not there
     - Transfers
     - Orders at risk
     - Repair the reservation
   * - Expired lot on the transfer (needs product expiry)
     - Transfers
     - Orders at risk
     - Shows what to do
   * - Waits for its own order while stock is free
     - Transfers
     - Orders at risk
     - Use the stock on hand
   * - Ready but not validated
     - Transfers
     - Orders at risk
     - Shows what to do
   * - Planned after the promised date
     - Transfers
     - Orders at risk
     - Shows what to do
   * - Not reserved
     - Transfers
     - Orders at risk
     - Check availability, Take the reservation, Take from another location or Order now
   * - Waiting for an earlier step
     - Transfers
     - Orders at risk
     - Reserve the earlier step or Open the earlier step
   * - Will leave negative stock
     - Transfers
     - Orders at risk
     - Shows what to do
   * - Odoo could not replenish it
     - Products and replenishment
     - Orders at risk
     - Open it (correct the route or vendor Odoo names)
   * - Reordering rule cannot supply
     - Products and replenishment
     - Orders at risk
     - Open it
   * - Short for confirmed orders
     - Products and replenishment
     - Orders at risk
     - Order now
   * - Replenishment waiting to be ordered
     - Products and replenishment
     - Orders at risk
     - Order now
   * - Reordering minimum below lead time use
     - Products and replenishment
     - Orders at risk
     - Raise the minimum
   * - Purchase not received and no receipt open (needs purchase stock)
     - Orders: purchase, sales, manufacturing, repair
     - Orders at risk
     - Create the missing transfer
   * - Sale not delivered and no delivery open (needs sale stock)
     - Orders: purchase, sales, manufacturing, repair
     - Orders at risk
     - Create the missing transfer
   * - Components not reserved (needs mrp)
     - Orders: purchase, sales, manufacturing, repair
     - Orders at risk
     - Check availability
   * - Repair parts not reserved (needs repair)
     - Orders: purchase, sales, manufacturing, repair
     - Orders at risk
     - Check availability
   * - Deliveries shipped incomplete
     - Orders: purchase, sales, manufacturing, repair
     - Orders at risk
     - Shows what to do
   * - Deliveries leaving late
     - Orders: purchase, sales, manufacturing, repair
     - Orders at risk
     - Shows what to do
   * - Vendor delivers late
     - Orders: purchase, sales, manufacturing, repair
     - Orders at risk
     - Use the real lead time
   * - Package is somewhere else
     - Transfers
     - Stock or value is wrong
     - Shows what to do
   * - More than asked for
     - Transfers
     - Stock or value is wrong
     - Shows what to do
   * - Stock held by a closed transfer
     - Stock records and quantities
     - Stock or value is wrong
     - Repair the reservation
   * - Negative stock
     - Stock records and quantities
     - Stock or value is wrong
     - Request a count
   * - Tracked stock without a number
     - Stock records and quantities
     - Stock or value is wrong
     - Request a count
   * - Stock stuck in transit
     - Stock records and quantities
     - Stock or value is wrong
     - Request a count
   * - Serial number in two places
     - Stock records and quantities
     - Stock or value is wrong
     - Request a count
   * - Stock does not match the move history
     - Stock records and quantities
     - Stock or value is wrong
     - Request a count
   * - Stock split over several records
     - Stock records and quantities
     - Stock or value is wrong
     - Clean stock records
   * - Stock dust left by rounding
     - Stock records and quantities
     - Stock or value is wrong
     - Clean stock records
   * - Package and content in different places
     - Stock records and quantities
     - Stock or value is wrong
     - Shows what to do
   * - Archived location with stock
     - Stock records and quantities
     - Stock or value is wrong
     - Request a count
   * - Lots on a product that is not tracked
     - Stock records and quantities
     - Stock or value is wrong
     - Shows what to do
   * - Stock of a product that does not track inventory
     - Stock records and quantities
     - Stock or value is wrong
     - Shows what to do
   * - Archived product with stock
     - Products and replenishment
     - Stock or value is wrong
     - Restore archived record
   * - Stock valued at zero (needs stock account)
     - Products and replenishment
     - Stock or value is wrong
     - Shows what to do
   * - Counts keep correcting the same product
     - Products and replenishment
     - Stock or value is wrong
     - Request a count
   * - Large count correction
     - Products and replenishment
     - Stock or value is wrong
     - Request a count
   * - Stock on record that orders do not find
     - Products and replenishment
     - Stock or value is wrong
     - Request a count
   * - Inventory value differs from the accounting (needs stock account)
     - Stock value and accounting
     - Stock or value is wrong
     - Shows what to do
   * - Value that does not fit the quantity (needs stock account)
     - Stock value and accounting
     - Stock or value is wrong
     - Shows what to do
   * - Receipt valued at zero (needs stock account)
     - Stock value and accounting
     - Stock or value is wrong
     - Shows what to do
   * - Count overtaken by moves
     - Locations and counts
     - Stock or value is wrong
     - Clear the outdated count
   * - Counts not applied
     - Locations and counts
     - Stock or value is wrong
     - Shows what to do
   * - Landed cost not validated (needs stock landed costs)
     - Orders: purchase, sales, manufacturing, repair
     - Stock or value is wrong
     - Validate the landed cost
   * - More received than ordered (needs purchase stock)
     - Orders: purchase, sales, manufacturing, repair
     - Stock or value is wrong
     - Shows what to do
   * - High scrap share
     - Products and replenishment
     - Money tied up
     - Shows what to do
   * - Dead stock
     - Products and replenishment
     - Money tied up
     - Shows what to do
   * - Slow moving stock
     - Products and replenishment
     - Money tied up
     - Shows what to do
   * - Stock above the reordering maximum
     - Products and replenishment
     - Money tied up
     - Shows what to do
   * - Lot past its removal date (needs product expiry)
     - Lots and expiry
     - Money tied up
     - Prepare scrap orders
   * - Lot close to its removal date (needs product expiry)
     - Lots and expiry
     - Money tied up
     - Shows what to do
   * - Transfer is still a draft
     - Transfers
     - Tidy up
     - Shows what to do
   * - Archived product or location
     - Transfers
     - Tidy up
     - Restore archived record
   * - Some lines not picked
     - Transfers
     - Tidy up
     - Mark lines as picked
   * - Products not tracked in stock
     - Transfers
     - Tidy up
     - Shows what to do
   * - Automation rules will run
     - Transfers
     - Tidy up
     - Shows what to do
   * - Counts overdue
     - Locations and counts
     - Tidy up
     - Request a count
   * - Manufacturing without a bill of materials (needs mrp)
     - Orders: purchase, sales, manufacturing, repair
     - Tidy up
     - Shows what to do
   * - Operation type ignores lots
     - Warehouse and accounting setup
     - Tidy up
     - Ask for existing lots
   * - Delivery reserves manually
     - Warehouse and accounting setup
     - Tidy up
     - Reserve at confirmation
   * - Rule without a source location
     - Warehouse and accounting setup
     - Tidy up
     - Shows what to do
   * - Valuation account or journal missing (needs stock account)
     - Warehouse and accounting setup
     - Tidy up
     - Shows what to do
   * - Partner location typed as stock
     - Warehouse and accounting setup
     - Tidy up
     - Shows what to do

14. Privacy, testing and support
================================

Privacy
-------

Inventory Doctor sends nothing outside your database and calls no outside service. It reads transfers, stock, products, locations, lots, orders and users inside Odoo only. Alert emails go through your own Odoo mail server to the user you choose.

How it was tested
-----------------

* 142 automated tests of the app (128 on a database with only Inventory installed): every check, every cure, causes and symptoms, urgency, money at stake, problems that come back, grouping, the vital signs, Examine, the menu and the daily valuation. All pass.
* Odoo's own Inventory, Inventory Valuation, Purchase stock and Sales stock test suites (1,409 tests) run with and without the app: the same results, 2 failures that come from Odoo itself either way.
* Upgrade from version 3.0, fresh install and install on a database with only Inventory: no warning.
* A browser run through every screen as an Inventory Administrator and as an Inventory User (50 screens): no console error and no error dialog.
* A test database with 6,000 products and 154,000 moves to measure the scan and the pages.
* Tested on Odoo 20 Community. Version 3.0 was tested on Odoo 20 Enterprise; this version was not tested again on Enterprise because the Enterprise 20 code was not available for this build.

Support
-------

Prisma Consulting, ceo@prismaconsults.com, www.prismaconsults.com
