# QuickBooks Online Connector for Odoo 20

Prisma Consulting, ceo@prismaconsults.com

Odoo runs sales, purchasing and stock; the accountant keeps the books in QuickBooks Online. This module keeps
the two in step, or moves a company from QuickBooks to Odoo.

## Connecting

1. Make an app once at developer.intuit.com (QuickBooks Online and Payments, Accounting scope).
2. In Odoo, Settings > QuickBooks: paste the client ID and secret, copy the redirect URI shown there into the
   app (Keys and OAuth > Redirect URIs). For webhooks, copy the webhook endpoint and paste back the verifier token.
3. QuickBooks > Dashboard > New, then Connect. Sign in with Intuit, pick the company, and you come back connected.
   Odoo reads the company, its preferences (sales tax, multicurrency, classes, locations, closed books) and its
   lists, and maps accounts, tax codes and terms by number, name and rate.
4. Finish setup lists what is left to map.

Sandbox companies use the development keys; live companies the production keys. Intuit gives production keys
after its app questionnaire; Settings shows the launch and disconnect URLs it asks for.

## What it does

Every flow has its own direction (off, to QuickBooks, from QuickBooks, both ways) on the QuickBooks company.

- Customers and vendors: matched by email, name or tax ID; names already used get a suffix; one QuickBooks
  contact per currency when needed.
- Products: one item per product (inventory, non inventory or service), one item per income account, or a
  single item.
- Invoices, credit notes, bills and vendor credits: sent when posted (or with the button), updated when posted
  again, voided or deleted when cancelled. US companies get TAX and NON marks and keep the Odoo tax amount;
  VAT and GST companies get a tax code on every line and the exact Odoo tax per rate. Discounts, classes and
  locations from analytic plans, document numbers with a rule for numbers already used, closed books, PDF
  attached, QuickBooks payment link kept, email from QuickBooks.
- Payments and vendor payments applied to their invoices and bills, partial or full; credit notes applied to
  invoices. Payments made in QuickBooks settle the Odoo invoice.
- Journal entries of chosen journals, one by one or as daily or monthly summaries (stock valuation, payroll,
  point of sale).
- Quotations as estimates, purchase orders, inventory counts as inventory adjustments.
- From QuickBooks: contacts, items, invoices, bills, credit notes, payments, journal entries, sales receipts,
  expenses, deposits and transfers.

Changes made in QuickBooks reach Odoo by webhook within a minute, with a regular change check (CDC) as a
safety net. Read calls are counted, because Intuit meters them.

## Reports and tools

Dashboard, queue with the reason and fix of every problem, health page, QuickBooks reports shown in Odoo
(profit and loss, balance sheet, trial balance, aging and more), trial balance set beside Odoo, nightly check of
open balances, sync activity, linked records, call log, sync summary PDF, opening balances from a trial balance
on a cut over date, mapping file download and upload, extra field mapping.

## Tests

`--test-tags /prisma_quickbooks_connector` runs the tests against a fake QuickBooks in the test folder.

## Odoo Enterprise

Tested on Odoo 20 Community and on Odoo 20 Enterprise (Accounting, Amazon, Subscriptions, Rental, Barcode, Quality, Documents, AvaTax and carrier apps installed together with all ten Prisma connectors).

### Changes in 20.0.1.1.1

- Payments recorded by Odoo Accounting without a journal entry are sent again to QuickBooks when their invoices change.
- Payments the connector records for money already settled on the platform or in the accounting system always get a journal entry, as Odoo Enterprise's own bank reconciliation does, so fees, differences and settlements are matched the same way on Community and Enterprise.
- With Odoo Accounting a settled invoice shows In payment until the bank statement is matched; the connector treats In payment as paid.
