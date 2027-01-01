=====================
Credit Control Online
=====================

Credit Control checks every customer's credit before you confirm a quotation,
post an invoice, validate a delivery, take a Point of Sale order on the
customer account or offer pay later in the online shop. You decide for each
group of customers whether Odoo only warns, holds the document for approval or
blocks it.

.. contents:: On this page
   :local:
   :depth: 2

Requirements
============

* Odoo 20, Community or Enterprise
* Sales and Invoicing (installed automatically)
* Optional: Inventory, Point of Sale and eCommerce. The matching checks switch
  on by themselves when these apps are installed.

Credit Control Online is made only of data (no Python code), so it runs on Odoo
Online as well as on Odoo.sh and On Premise. It needs the Automation Rules app,
which is installed with it. Install only one of the two editions in a
database.

Installation
============

Odoo Online
-----------

1. Buy the app and click Install on its store page.
2. Or open Apps, Import Module, choose the zip file and click Import.

Odoo.sh and On Premise
----------------------

Copy the folder ``prisma_credit_control_online`` (and the folders ending in
``_stock``, ``_pos`` and ``_website``) into your addons path, update the apps
list and activate Credit Control Online.

The delivery, Point of Sale and website parts install by themselves when
Inventory, Point of Sale or eCommerce is present.

What happens at installation
----------------------------

* Each company gets a policy called Standard terms. It only warns: nothing is
  held or blocked until you change it.
* A credit file is created for every customer with a limit, an open invoice
  or a confirmed order.
* Limits already set on contacts are kept and used.
* Sales administrators and accounting managers become credit managers.
  Salespeople and billing users can see credit figures and ask for approval.

Upgrading
=========

Install the new version over the old one and click Upgrade on the app. Your
policies, limits, approval levels, holds, requests and settings stay as they
are.

Uninstalling
============

Uninstalling removes credit files, policies, requests and the check log.
Credit limits stay on the contacts, so nothing is lost if you install the app
again later.

Access rights
=============

Credit Control adds three levels under Settings, Users, Credit Control.

User
    Sees credit figures, banners and holds. Can ask for a release, a new limit
    or a temporary increase. Given to salespeople and billing users.

Approver
    Approves or refuses requests within the approval levels. Can mark credit
    reviews as done.

Manager
    Changes limits directly, edits policies and settings, puts customers on
    hold or makes them exempt and approves any request.

Getting started in five minutes
===============================

1. Open Credit Control, Configuration, Policies and open Standard terms.
2. Choose what happens Over the Limit: Warn only, Hold for approval or Block.
3. Choose what happens with overdue invoices and how many grace days you give.
4. Open a customer and click Credit Available (or open Credit Control,
   Customers, Credit Files) and enter the Credit Limit.
5. Create a quotation for that customer above the limit and click Confirm.

The screens
===========

Dashboard
---------

Credit Control, Dashboard shows the credit position of the current company in
the look of Odoo's own Dashboards app: score cards at the top, then charts and
top lists. Filter the whole dashboard by salesperson or policy at the top.

* Score cards: exposure, open invoices with days sales outstanding, overdue
  and its share, orders not invoiced, limits in use and the share used, credit
  still available, customers over the limit, customers paying late, customers
  on hold, requests waiting for approval, invoices due in 30 days and payments
  collected in 30 days.
* Charts: receivable ageing (not due, 1 to 30, 31 to 60, 61 to 90 and over 90
  days), customers by status, credit checks per day for the last 30 days and
  the largest exposure against the limit.
* Lists: needs attention, waiting for approval, recent checks, by salesperson,
  by policy, approvals in the last 30 days (approved, refused, time to decide,
  temporary increases, reviews due, exempt customers) and where checks happen.
* Credit files: every customer with limit, open invoices, orders, unallocated
  payments, exposure, available, share used, overdue, days late, next review
  and status. Search, sort by any column, open as a list or export.

Every card, bar, slice and row opens the standard Odoo screen behind it: the
credit files, the invoices, the payments, the requests or the check log. A
check on a document you are not allowed to open shows the check itself.
Refresh recalculates every credit file.

Credit files
------------

There is one credit file per customer and company. It shows:

* Credit Limit and Limit in Use (the limit plus any temporary increase)
* Open Invoices, Unallocated Payments, Orders Not Invoiced, Draft Invoices and
  Other Open Sales (Point of Sale orders on the customer account while the
  session is open)
* Exposure, Available credit and Used percentage
* Overdue amount and the number of days the oldest invoice is late
* Ageing in five buckets
* Policy, hold, exemption, credit controller and review dates
* Temporary increases, requests and the full history in the chatter

Buttons: Refresh, Request Limit Change, Temporary Increase, Remove Hold, Mark
Reviewed and Print Statement. Managers put a customer on hold with the On Hold
box on the Policy and hold tab. The smart buttons open the
open items, the waiting requests and the check log for this customer.

Contacts, quotations, invoices and deliveries
---------------------------------------------

* The contact form has a Credit Available button and a red line when the
  customer is on hold.
* Quotations, draft invoices and deliveries show a banner as soon as the
  customer is close to the limit, over it, overdue or on hold. When the
  document would be held, the banner has a Request Approval button.
* The quotation list has a Credit Approval column and a filter for orders
  waiting for credit approval.

Approvals
---------

Credit Control, Customers, Approvals lists every request. Filters show the
ones waiting for you, your own requests, document releases and limit changes.
Open a request to Approve, Refuse, Check Again or Cancel it.

Temporary increases
-------------------

A temporary increase adds an amount to the limit between two dates. It ends by
itself on the last day. Managers can end it earlier.

Reports
-------

* Exposure Analysis: pivot and graph of exposure, limits and overdue amounts by
  policy, status, controller or company.
* Check Log: every warning, hold, block and release with the figures at that
  moment, the user and the document. Pivot and graph views are included.
* Approvals pivot: requests by decision maker and outcome.
* Credit Statement: a PDF for the customer with the limit, exposure, ageing
  and every open item.

How the check works
===================

Exposure
--------

Exposure is what the customer owes plus what they have ordered and not yet
been invoiced for. Each policy decides what counts:

* Open invoices and credit notes
* Unallocated payments (deducted)
* Confirmed orders not yet invoiced plus Point of Sale orders on the customer
  account while the session is open
* Draft invoices (off by default)

Orders and invoices of contacts and branches count on their parent company, so
the whole group shares one limit.

The limit
---------

The limit in use is the customer's own limit (or the policy's starting limit
when the customer has none) plus any active temporary increase. A limit of 0
means no limit; the policy decides what happens to customers without one.

Rules
-----

For each document the app adds the new amount to the exposure and checks:

* Customer on hold: the policy's Customer on Hold action
* No limit: the action for Customers Without a Limit
* Over the limit, after the tolerance: the Over the Limit action
* Above the warning percentage: a warning
* Overdue invoices older than the grace days and above the minimum amount: the
  Overdue Action

The strictest result wins. Exempt customers are never checked.

Actions
-------

Allow
    Nothing happens.

Warn only
    The banner is shown, the document goes through and a note is added to the
    document and the check log.

Hold for approval
    The document stops with a clear message. The banner on the document has a
    Request Credit Approval button.

Block
    The document stops. Only a credit manager can release it.

Where the check runs
--------------------

Each policy switches every checkpoint on or off:

* Quotation confirmation. Orders already paid in full online are skipped when
  Skip Orders Paid Online is ticked.
* Invoice posting. Amounts already counted on the sales order are not counted
  twice.
* Delivery validation (needs Inventory). The check looks at holds, the limit
  and overdue invoices.
* Point of Sale customer account (needs Point of Sale).
* Website pay later (needs eCommerce).

Approvals in detail
===================

1. The salesperson clicks Request Approval on the held document or banner,
   adds a reason and sends it.
2. The request goes to the first approval level whose amount covers the excess.
   Without levels it goes to the credit managers.
3. Approvers get a to do and an email.
4. On approval the order is confirmed or the invoice posted automatically
   (setting Continue After Approval). The release also covers the invoices
   and deliveries of the same order.
5. If the order grows after approval, a new approval is needed.
6. Waiting requests are approved by themselves when a payment brings the
   customer back within the terms (setting Release on Payment, checked every
   hour and after each payment).

Limit changes and temporary increases follow the same path. Credit managers
can change a limit directly; every change is recorded in the chatter.

Point of Sale
=============

When a cashier takes a payment with a Customer Account method, the till asks
the server about the customer's credit before it validates the order.

* Warning: the cashier sees the message and can continue or go back.
* Hold: the sale is refused. A cashier logged in as POS manager can continue
  when POS Managers Can Override is ticked. Every override is logged.
* Block: the sale is refused.

If the till is offline it follows the setting When the Till Is Offline: allow
the sale or refuse it. Only the outcome and a short message reach the till,
never the customer's full figures.

Website
=======

Payment methods where the customer pays later (Pay on Invoice and Cash on
Delivery by default) are hidden at checkout when the customer would be held or
blocked. Customers see the Shop Message instead and can still pay online. Tick
Sale on Credit on any other payment provider to treat it the same way.

If an order paid online would be stopped by a rule, the payment is never
refused: the order goes through, a note is added and the credit controller
gets a to do to review it.

Configuration
=============

Settings
--------

Credit Control, Configuration, Settings:

Credit Control Active
    Switch every check off without losing anything.
Default policy
    Used when a customer has no policy of their own and no tag linked to one.
Credit controller
    Receives review reminders for customers without a controller.
Credit Banner
    Show the credit position on quotations, draft invoices and deliveries.
Approval levels
    Who may approve how much.
Notify Approvers
    To dos and emails for new requests.
Continue After Approval
    Confirm the order or post the invoice after approval.
Release on Payment
    Approve waiting requests once the customer is back within the terms.
Note on Warnings
    Add a note to the document when a warning is shown at confirmation.
Tell the Customer
    Email the customer when an order waits for approval. The email can be
    changed.
Review Reminders
    To dos when a credit review is due.
When the Till Is Offline and POS Managers Can Override
    Point of Sale behaviour.
Shop Message
    Text shown at checkout when pay later is hidden.

Policies
--------

Each policy has:

* Over the Limit action, Warn From percentage, Tolerance percentage, Starting
  Limit and the action for Customers Without a Limit
* Check Overdue Invoices, Overdue Action, Grace Days, Ignore Overdue Below and
  the action for customers on hold
* Where it checks: quotations, invoices, deliveries, Point of Sale and website,
  and Skip Orders Paid Online
* What counts: open invoices, unallocated payments, orders not invoiced and
  draft invoices
* Customer tags: customers with one of these tags get the policy
* Review Every (Months): 0 switches reviews off

A customer's policy is chosen in this order: the policy set on the credit
file, then the first policy linked to one of the customer's tags, then the
company default.

Approval levels
---------------

Each level has a name, an amount (Up To), the request types it covers and the
approvers. A request goes to the first level whose amount covers it; a level
with no amount covers everything.

Scheduled jobs
--------------

* Credit Control: refresh credit files, every hour. Builds missing credit
  files, refreshes every figure, ends temporary increases and approves waiting
  requests that are back within the terms.
* Credit Control: review reminders, every day.

Both can be changed under Settings, Technical, Scheduled Actions.

Multi company
-------------

Limits, policies, approval levels, credit files and requests are kept per
company. A customer can have a different limit in each company. Users only see
the companies they are allowed in.

Differences with the full edition
=================================

The Online edition offers the same policies, credit files, approvals, levels,
temporary increases, reviews, dashboard, reports, statement, Point of Sale and
website checks. Because Odoo Online does not allow Python code, a few things
work differently:

* A held document shows a message; the request is made with the Request Credit
  Approval button on the banner instead of a button inside the message.
* Held and blocked attempts are not written to the check log, because the
  stopped action is undone together with everything it wrote. Warnings,
  releases and Point of Sale outcomes are logged. Every request keeps the
  check result.
* The server log of the database shows a line each time an automation rule
  stops a document. This is normal.
* A POS till that has not yet talked to the server since it opened allows
  Customer Account sales while offline; after the first check it follows the
  When the Till Is Offline setting.

Security and privacy
====================

* No data leaves your database. The app makes no outside calls.
* The only message sent outside is the optional email to the customer, sent
  through your own mail server.
* Credit limits can only be changed by credit managers or through an approved
  request. Every change, hold and decision is recorded.
* Salespeople can read credit figures but cannot change them.

Troubleshooting
===============

The banner does not show
    Check that Credit Control Active and Credit Banner are ticked, that the
    checkpoint is ticked on the policy and that the customer is not exempt.

Figures look old
    Click Refresh on the credit file or Refresh Figures on the dashboard.
    Figures also refresh after every confirmation, posting and payment.

A request went to the wrong person
    Check the approval levels: the first level whose amount covers the request
    is used.

An approved order was not confirmed
    Read the chatter of the request: if the order could not be confirmed (for
    example a missing product setting) the reason is written there. Confirm
    the order by hand.

Point of Sale lets every sale through
    Check that the payment method type is Customer Account and that Point of
    Sale Customer Account is ticked on the policy.

Reference
=========

Statuses
--------

No limit, In good standing, Close to limit, Over limit, Overdue, On hold.

Check outcomes
--------------

Warned, Held, Blocked, Released by approval.

Support
=======

Prisma Consulting, ceo@prismaconsults.com, https://www.prismaconsults.com
