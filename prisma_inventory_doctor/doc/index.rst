================
Inventory Doctor
================

Inventory Doctor tells you in plain words why a receipt, delivery or internal transfer will not
validate, and offers a fix you can apply in one click. It also repairs broken reservations, shows
where stock really is, explains which route Odoo will use and keeps a dashboard of everything
that is stuck.

.. contents:: On this page
   :local:
   :depth: 2

Requirements
============

* Odoo 20, Community or Enterprise
* The Inventory app
* Works on Odoo.sh and On Premise. It contains Python code, so it does not install on Odoo Online.

Inventory Valuation, Purchase, Sales, Manufacturing and Automation Rules are optional. When they
are installed, the checks that concern them switch on by themselves.

Installation
============

Odoo.sh
-------

1. Add the module folder ``prisma_inventory_doctor`` to your repository branch for Odoo 20.
2. Push the branch. Odoo.sh builds it.
3. In Odoo, open **Apps**, remove the Apps filter, search for *Inventory Doctor* and click
   **Activate**.

On Premise
----------

1. Copy the folder ``prisma_inventory_doctor`` into one of your addons folders.
2. Restart the Odoo service.
3. Open **Apps**, click **Update Apps List**, search for *Inventory Doctor* and click
   **Activate**.

Upgrading
=========

Replace the module folder with the new version, restart Odoo and click **Upgrade** on the app
in **Apps**. Your settings, the switched off checks, the severities you changed, the fix
permissions and your sales channels are kept.

Access rights
=============

Inventory Doctor uses the Inventory groups you already have.

.. list-table::
   :header-rows: 1

   * - Group
     - What they can do
   * - Inventory User
     - Diagnose transfers, see findings and the dashboard, use the stock truth report and the
       route explainer, apply fixes that are open to users, ignore findings.
   * - Inventory Administrator
     - Everything above, plus fixes that change reservations or locations, reservation repair,
       the settings, the list of checks and fixes, and sales channels.

Who may use each fix is set per fix in **Inventory > Configuration > Inventory Doctor > Fixes**.

Getting started
===============

1. Open any transfer that is waiting or ready and click **Diagnose** in the header.
2. When something stands in the way, a yellow banner at the top lists it, and the **Doctor** tab
   shows every finding with what it means.
3. Click **Fix** next to a finding to apply the suggested fix. Fixes that change data ask you to
   confirm first.
4. Open **Inventory > Doctor > Dashboard** to see every kind of problem and how many are open.

The scheduled scan runs every hour by default, so after the first hour the dashboard and the
banner are filled without anyone clicking Diagnose.

Screens
=======

Diagnose button and banner
--------------------------

**Diagnose** runs every active check on the transfer. Findings that block validation make the
transfer *Blocked*; findings that need attention make it *Needs attention*. The banner shows the
first six of them. Click **Check again** after you change something.

When the transfer passes every check, Inventory Doctor can run a *validation rehearsal*: it runs
the real validation inside a test that is always rolled back. If Odoo or another app would still
refuse the transfer, the rehearsal shows the exact message and the app it came from. Nothing is
saved and no email is sent during the rehearsal.

Doctor tab
----------

* **Status** and **Last diagnosis** of the transfer
* **Age**: on time, late or very late, compared with the deadline or the scheduled date
* **Findings**: severity, problem, what it means, a **Fix** button and an **Ignore** button
* **Print diagnosis**: a PDF with the findings and the transfer story
* **Transfer story**: where the transfer comes from, earlier and next steps, backorders and
  returns, the backorder rule and the reservation rule of its operation type

Open a finding to see the related transfers and, for stock that cannot be reserved, the list of
places where free stock of the product is. An administrator can click **Take from here** to
reserve the stock from one of those locations.

Dashboard
---------

**Inventory > Doctor > Dashboard** shows one card per kind of problem with the number of open
findings, coloured by severity. Click a card to see the findings behind it.

Stuck transfers
---------------

**Inventory > Doctor > Stuck transfers** lists open transfers that are blocked or need
attention, grouped by age. The transfer list also gets a *Doctor* column and the filters
*Blocked*, *Needs attention*, *Late* and *Not diagnosed yet*.

All findings
------------

Every finding of transfers and stock, with list, pivot and graph views. Group by problem,
operation type, product or severity. Solved and ignored findings stay here as history.

Stock truth
-----------

**Inventory > Doctor > Stock truth** shows, for a location and its sub locations, on hand,
reserved, free, incoming, outgoing and forecast quantities of each product, with the stock
problems found for it. The **Sales channels** tab compares what each channel should publish
with what it last published.

Administrators can click **Scan stock, then show** to run the stock checks first.

Route explainer
---------------

**Inventory > Doctor > Route explainer** shows the steps Odoo takes to bring a product to a
customer, to the warehouse or to a location: which route and rule apply, why that route was
chosen, the operation type, the putaway location and the removal strategy. Push steps that Odoo
creates after a step is done are shown too. When no rule exists, it says so and lists the routes
that were considered.

Fix log
-------

**Inventory > Doctor > Fix log** records every fix that changed data: when, who, which transfer
or product, and whether it worked.

Configuration
=============

Settings
--------

**Inventory > Configuration > Settings**, block *Inventory Doctor*:

.. list-table::
   :header-rows: 1

   * - Setting
     - What it does
   * - Show blockers on the transfer
     - Shows the banner on transfers that were diagnosed with a problem.
   * - Point to Diagnose in validation errors
     - Adds a line to validation errors that tells the user to click Diagnose.
   * - Test validation safely
     - Runs the validation rehearsal when no other check blocks the transfer.
   * - Apps allowed during the test
     - Apps outside Odoo that add their own steps to validation are listed. The rehearsal waits
       until you allow them, because some of them may contact an outside system (for example a
       connector that confirms a shipment to a marketplace).
   * - Late after, Very late after
     - Days after the deadline or scheduled date.
   * - Scheduled scan, Every, Transfers per scheduled scan
     - How often open transfers and stock are checked, and how many transfers per run. The
       oldest checked transfers go first.
   * - Alerts, Alert for, Alert when nobody is responsible
     - An activity on the transfer for its responsible user, or one email summary per day, for
       blocked transfers of the chosen age.
   * - Operation types to skip
     - Transfers of these types are never diagnosed.

Checks
------

**Inventory > Configuration > Inventory Doctor > Checks**. Switch any check off, change its
severity (blocks validation, needs attention, good to know) or change the order.

Fixes
-----

**Inventory > Configuration > Inventory Doctor > Fixes**. Choose which group may use each fix,
whether it asks for confirmation, or switch it off.

Sales channels
--------------

**Inventory > Configuration > Inventory Doctor > Sales channels**. A channel is any place where
you publish stock.

* **Stock taken from**: the locations that feed the channel
* **Formula**: free to use, on hand or forecast
* **Safety buffer**: a fixed quantity or a percentage kept back
* **Published quantity is stored in**: optional; the model, product field and quantity field
  where another app keeps the quantity it last sent, with an optional filter

When the Prisma Amazon or bol.com connector is installed, a channel is created for it.

Troubleshooting
===============

**The banner does not show.** The transfer has not been diagnosed yet, or the setting *Show
blockers on the transfer* is off. Click Diagnose.

**The rehearsal says it was skipped.** An app outside Odoo changes validation. Check with its
author that it does not contact an outside system during validation, then allow it in the
settings.

**"It is not possible to unreserve more products than you have in stock".** Run *Scan stock,
then show* in Stock truth or wait for the scheduled scan, open the *Reserved quantity does not
match* finding and apply *Repair the reservation*.

**A fix button is missing.** The fix is switched off or your group may not use it. An
administrator can change this in Fixes.

**The dashboard shows old numbers.** The scheduled scan is off or runs rarely. Use *Scan
everything now* in the Doctor menu.

Reference
=========

Transfer checks
---------------

.. list-table::
   :header-rows: 1

   * - Check
     - Default
     - What it looks at
   * - Transfer is still a draft
     - Good to know
     - Validate confirms a draft first and tries to reserve.
   * - Transfer has no products
     - Blocks
     - A transfer without lines.
   * - No quantity entered or reserved
     - Blocks
     - Every line is at zero.
   * - Lot or serial number missing
     - Blocks
     - Tracked products without a lot or serial number.
   * - Serial number with more than one unit
     - Blocks
     - A serial number line above one unit.
   * - Serial number used twice
     - Blocks
     - The same number on two lines, or received while already in stock.
   * - Lot belongs to another product
     - Blocks
     - The lot was made for a different product.
   * - New lot not allowed here
     - Blocks
     - A new lot name on an operation type that does not create lots.
   * - Quantity does not fit the unit
     - Blocks
     - More decimals than the Product Unit precision.
   * - View location used on a line
     - Blocks
     - A view location as source or destination.
   * - Records from different companies
     - Blocks
     - Products, locations or lots of different companies.
   * - Lot needed for lot valuation
     - Blocks
     - Products valued per lot received without a lot.
   * - User cannot validate
     - Blocks
     - Missing rights on transfers or their lines.
   * - Not reserved
     - Needs attention
     - Demand that is not reserved, where the stock is and who holds it.
   * - Waiting for an earlier step
     - Needs attention
     - An earlier transfer in the chain is not done.
   * - Package is somewhere else
     - Needs attention
     - The package sits in another location.
   * - Archived product or location
     - Needs attention
     - Archived records still used.
   * - Will leave negative stock
     - Needs attention
     - Validating takes more than the location holds.
   * - More than asked for
     - Needs attention
     - Quantity above the demand.
   * - Some lines not picked
     - Good to know
     - Only picked lines are validated.
   * - Products not tracked in stock
     - Good to know
     - Products without Track Inventory.
   * - Automation rules will run
     - Good to know
     - Automation rules on transfers.
   * - Test validation result
     - Blocks
     - The rehearsal result.

Stock checks
------------

.. list-table::
   :header-rows: 1

   * - Check
     - Default
     - What it looks at
   * - Reserved quantity does not match
     - Blocks
     - Stored reservations against open transfer lines, and reservations above what is on hand.
   * - Stock held by a closed transfer
     - Needs attention
     - Done or cancelled transfers that still reserve stock.
   * - Negative stock
     - Needs attention
     - Locations below zero.
   * - Stock on a view location
     - Blocks
     - Stock recorded on a view location.
   * - Tracked stock without a number
     - Needs attention
     - Lot or serial products without a number.
   * - Serial number in two places
     - Needs attention
     - A serial number above one unit or in two locations.
   * - Stock in the wrong company
     - Blocks
     - Stock recorded for a company other than the location owner.

Fixes
-----

.. list-table::
   :header-rows: 1

   * - Fix
     - Default group
     - What it does
   * - Open the lines
     - User
     - Opens the detailed lines to enter lots, serial numbers or quantities.
   * - Open the earlier step
     - User
     - Opens the transfer this one waits for.
   * - Open the stock
     - User
     - Opens the stock records concerned.
   * - Check availability
     - User
     - Reserves free stock.
   * - Reserve again
     - User
     - Releases and reserves the transfer again.
   * - Mark lines as picked
     - User
     - Marks lines with a quantity as picked.
   * - Round to the unit
     - User
     - Rounds quantities to the unit precision.
   * - Restore archived record
     - Administrator
     - Restores the archived product or location.
   * - Take the reservation
     - Administrator
     - Takes the stock held by other transfers, then reserves them again from what is left.
   * - Take from another location
     - Administrator
     - Takes the stock from a location where it is free.
   * - Repair the reservation
     - Administrator
     - Releases reservations of closed transfers and sets reserved quantities to what open
       transfers really reserve.

Privacy
=======

Inventory Doctor sends nothing outside your database. It reads transfers, stock, products,
locations, lots and users inside Odoo only. Alert emails go through your own Odoo mail server
to the user you choose.

Support
=======

Prisma Consulting, ceo@prismaconsults.com, https://www.prismaconsults.com
