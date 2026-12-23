# Shopify Connector for Odoo 20

Connects one or more Shopify stores to Odoo 20 through the Shopify GraphQL Admin API
(version 2026-10 by default). Version 3.0.

## Connecting

One time: create a Shopify app in the Dev Dashboard and paste its client ID and secret in
Settings > Shopify (the App URL, redirection URL and scopes to paste in Shopify are shown there).
Then Configuration > Connect a store: type the shop address, approve the app in Shopify, and Odoo
is back with the store connected. Connecting reads only the shop details and locations; nothing
is imported or sent until Sync with Shopify is switched on. Disconnect removes the app and its
webhooks from the shop and keeps every record in Odoo. Removing the app in the Shopify admin
disconnects the store by itself. Tokens are the expiring offline tokens Shopify requires since
December 2026 and are renewed on their own.

## Orders

- Shopify taxes, line and order discounts, shipping, tips and gift cards. Totals match Shopify
  to the cent; small differences go on a rounding line, larger ones stop the order for review.
- Customers named from the customer or its addresses, never from the email when a name exists.
  Fallback customer for orders without one.
- Order rules route orders by tag, sales channel, gateway, shipping method, country or amount
  to a warehouse, team, salesperson, workflow or tags, or keep them as quotations.
- Payment workflow per gateway: confirm, invoice, post, register payment. Steps left undone
  run when Shopify reports the payment later, or with Run Shopify workflow on the order.
- Orders Shopify rates as risky are kept as quotations for review.
- Cancellations, refunds as credit notes, and returns for refunds that restock items.
- Shopify order tags become order tags. Shop currency or the currency the customer paid in.

## Products, prices, stock

- Match existing products by SKU, barcode, both, or never. Switches decide what Shopify may
  change in Odoo (name, price, cost, weight, SKU, barcode, type, description).
- Tags, categories from the product type, metafields, archive when deleted in Shopify.
- Send products to Shopify; send prices from a pricelist with compare-at prices.
- Send free, on hand or forecast quantities per location, with units held back, only when
  they change. Stock comparison screen. Set Odoo stock from Shopify for a first go-live.

## Customers and payouts

- Import customers with tags; send Odoo contacts to Shopify.
- Import Shopify Payments payouts with their transactions, linked to orders, with a bank
  statement line for each paid payout.

## Mappings

Shipping methods to carriers, Shopify taxes to Odoo taxes, and any Shopify value to any Odoo
field of orders, products, variants or contacts.

## Reports

Store dashboard (sales today, 7 and 30 days, change, average order, refunds, best seller),
sales analysis by store and gateway, products sold, payouts, sync health, and a PDF sales
summary.

## Reliability

Signed webhooks checked, duplicates dropped, missing webhooks put back. Every failure is kept
with its reason and fix; timeouts and rate limits are retried without using up attempts. The
responsible person gets a to-do. Optional API call log.

## Settings

Settings > Shopify holds every option of every store (choose the store at the top): sync switch,
webhooks, which orders come in, order reference, customer note, risk hold, sales defaults,
payment terms, invoicing and payment steps, invoice email, refunds and returns, taxes (Shopify or
Odoo with fiscal position), analytic account, cancellations sent to Shopify, customers,
products, prices, stock, shipments, payouts and notifications, plus the schedules, retry rules
and logs shared by all stores.

## Requirements

Odoo 20, Community or Enterprise, on premise or Odoo.sh. The module contains Python code, so it
cannot be installed on Odoo Online.

## Shopify app scopes

Required: read_products, write_products, read_inventory, write_inventory, read_locations,
read_orders, read_customers, read_merchant_managed_fulfillment_orders,
write_merchant_managed_fulfillment_orders.

Optional: read_all_orders, write_customers, read_shopify_payments_payouts,
read_assigned_fulfillment_orders, write_assigned_fulfillment_orders, write_orders.

## Tests

    odoo-bin -d <db> -i prisma_shopify_connector --test-tags /prisma_shopify_connector

The tests talk to a fake Shopify kept in `tests/fake_shopify.py`.
