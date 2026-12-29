# Control Catalogue

40 standard controls are switched on at install; 17 library controls are switched off until you or the Advisor turn them on. Controls of an app you do not use (for example Manufacturing) stay hidden until the app is installed. Area, framework, risk level, allowed flagged records, setting, extra filter and responsible person are all editable per control, and you can add your own rules (see README).

## Inventory & Valuation

| Control | Risk | What it checks | Setting (default) | Allowed | Frameworks | |
|---|---|---|---|---|---|---|
| Negative stock on hand | High | Internal location quantity below zero | - | 0 | SOX / COSO internal control, IFRS / IAS accounting |  |
| Storable stock valued at zero cost | High | Positive on-hand quantity with product cost = 0 | - | 0 | IFRS / IAS accounting |  |
| Overdue warehouse transfers | Medium | Ready/waiting transfer past its scheduled date | Grace period (days) (0) | 0 | Internal policy |  |
| Scrap & write-offs (recent) | Low | Validated scrap orders within the look-back window | Look-back period (days) (30) | 10 | Internal policy |  |
| Counted but unapplied adjustments | Medium | Inventory count entered but not applied | - | 0 | SOX / COSO internal control |  |
| Cycle counts overdue | Low | Scheduled count date has passed for stocked quants | Grace period (days) (0) | 0 | Internal policy |  |
| Slow-moving & dead stock | Medium | Stock not sold, consumed or shipped out for longer than the setting (or since it arrived, if it never left) | No movement for (days) (180) | 0 | IFRS / IAS accounting |  |
| Expired lots still in stock | Medium | Lots past their expiration date with quantity on hand | - | 0 | Internal policy | Library |

## Manufacturing

Needs the Manufacturing app.

| Control | Risk | What it checks | Setting (default) | Allowed | Frameworks | |
|---|---|---|---|---|---|---|
| Late manufacturing orders | Medium | Open order past its deadline, or past its planned end when it has no deadline | Grace period (days) (0) | 0 | Internal policy |  |
| Manufacturing cost swings | Medium | Order finished in the last 90 days whose real cost per unit (components at their valuation + operation time x work centre cost) differs from the usual cost of that product (middle value of its recent orders; product cost when there is only one order) | Allowed difference (%) (10) | 0 | SOX / COSO internal control, IFRS / IAS accounting |  |
| Work centres below their efficiency target | Low | Work centre whose OEE over the last 30 days is below the OEE target set on the work centre | - | 0 | Internal policy |  |

The Manufacturing dashboard also shows every work centre with its efficiency (OEE) against target, utilisation
(productive hours / working hours of its calendar, last 30 days), open work in hours and late work orders.
The Inventory dashboard shows stock age: stock value moving (0-90 days), slowing (91-180), slow-moving (181-365) and dead (over a year).

## Sales & Revenue

| Control | Risk | What it checks | Setting (default) | Allowed | Frameworks | |
|---|---|---|---|---|---|---|
| Delivered but not invoiced | High | Delivered quantity greater than invoiced quantity on confirmed orders | - | 0 | IFRS / IAS accounting |  |
| Zero-price sales lines | Medium | Confirmed product line with unit price 0 | - | 0 | Internal policy | Library |
| Discounts above policy | Medium | Confirmed line discount above the policy limit | Maximum discount (%) (20) | 0 | SOX / COSO internal control |  |
| B2B orders without customer tax ID | Low | Confirmed order for a company customer without VAT/Tax ID | - | 0 | Tax compliance | Library |
| Stale quotations | Low | Draft or sent quotation older than the limit | Older than (days) (30) | 0 | Internal policy |  |
| Sold below cost | High | Line subtotal lower than quantity × product cost | Look-back period (days) (90) | 0 | Internal policy |  |
| Invoiced but not delivered | Medium | Invoiced quantity greater than delivered quantity (storable products) | - | 0 | SOX / COSO internal control, IFRS / IAS accounting |  |
| Large customer credit notes | Medium | Customer credit notes above the amount in the last 90 days | Minimum untaxed amount (5000) | 0 | IFRS / IAS accounting | Library |
| Confirmed orders without payment terms | Low | Confirmed sales orders with no payment terms | - | 0 | Internal policy | Library |

## Procurement & Accruals

| Control | Risk | What it checks | Setting (default) | Allowed | Frameworks | |
|---|---|---|---|---|---|---|
| Goods received not invoiced (GRNI) | High | Received quantity greater than billed quantity | - | 0 | IFRS / IAS accounting |  |
| Zero-cost purchase lines | Medium | Confirmed PO line with unit price 0 | - | 0 | IFRS / IAS accounting |  |
| Late vendor deliveries | Medium | Confirmed PO not fully received after the expected date | Grace period (days) (0) | 0 | Internal policy |  |
| Billed but not received | High | Billed quantity greater than received quantity (storable products) | - | 0 | Fraud prevention |  |
| Stale RFQs / pending approvals | Low | RFQ or PO awaiting approval older than the limit | Older than (days) (30) | 0 | SOX / COSO internal control |  |
| Bill price differs from PO price | Medium | Vendor bill line price differs from the purchase order price by more than the allowed % | Allowed difference (%) (5) | 0 | Fraud prevention | Library |
| Large POs without second approval | Medium | Confirmed POs above the amount while two-step approval is off or set higher | Amount needing approval (10000) | 0 | SOX / COSO internal control | Library |

## Finance & Ledgers

| Control | Risk | What it checks | Setting (default) | Allowed | Frameworks | |
|---|---|---|---|---|---|---|
| Overdue customer receivables | High | Open receivable item past its due date | Grace period (days) (0) | 0 | IFRS / IAS accounting |  |
| Overdue vendor payables | Medium | Open payable item past its due date | Grace period (days) (0) | 0 | Internal policy |  |
| Stale draft customer invoices | Medium | Customer invoice or credit note in draft longer than the limit | Older than (days) (7) | 0 | IFRS / IAS accounting |  |
| Stale draft vendor bills | Medium | Vendor bill or refund in draft longer than the limit | Older than (days) (7) | 0 | IFRS / IAS accounting |  |
| Unapplied customer credit notes | Low | Posted credit note not (fully) reconciled | - | 0 | Internal policy |  |
| Possible duplicate vendor bills | High | Same vendor and same bill reference on more than one bill | - | 0 | Fraud prevention |  |
| Vendor bills without purchase order | Low | Posted bill above the amount with no line linked to a PO | Untaxed amount above (1000) | 0 | Internal policy |  |
| Posted entries dated in the future | Medium | Posted journal entry with accounting date after today | - | 0 | SOX / COSO internal control |  |
| Unreconciled bank transactions | Medium | Bank statement line not reconciled after the limit | Older than (days) (30) | 0 | Internal policy |  |
| Books not locked after period end | Medium | Company fiscal lock date missing or older than the limit | Max days since lock date (45) | 0 | SOX / COSO internal control |  |
| Customers above credit limit | Medium | Receivable balance higher than the customer credit limit | - | 0 | Internal policy |  |
| Round-amount vendor bills | Medium | Vendor bills in the last 90 days whose total is an exact multiple of 100 | Minimum bill total (1000) | 0 | Fraud prevention | Library |
| Entries dated on weekends | Low | Posted entries with an accounting date on Saturday or Sunday | Look-back period (days) (90) | 0 | Internal policy | Library |
| Large manual journal entries | Medium | Posted miscellaneous entries above the amount (last 90 days) | Minimum amount (10000) | 0 | SOX / COSO internal control | Library |
| Back-dated entries | Medium | Entries created in the last 30 days but dated far in the past | Days between entry and accounting date (30) | 0 | SOX / COSO internal control | Library |

## Master Data

| Control | Risk | What it checks | Setting (default) | Allowed | Frameworks | |
|---|---|---|---|---|---|---|
| Business partners without tax ID | Low | Company customer/vendor with empty VAT/Tax ID | - | 0 | Tax compliance, Data quality |  |
| Products without internal reference | Low | Saleable or purchasable goods without SKU | - | 0 | Data quality |  |
| Storable products without cost | High | Storable product with cost = 0 | - | 0 | IFRS / IAS accounting, Data quality | Library |
| Customers without email or phone | Low | Company customer with neither email nor phone | - | 0 | Data quality | Library |
| Duplicate tax IDs (possible duplicate partners) | Medium | Same VAT/Tax ID on more than one commercial partner | - | 0 | Fraud prevention, Tax compliance |  |
| Bank account shared by different partners | High | One bank account number registered on two or more partners | - | 0 | Fraud prevention, Data quality |  |
| Sales price below cost | Medium | Saleable product whose list price is lower than its cost | - | 0 | Data quality | Library |
| Stocked products without barcode | Low | Storable saleable product with no barcode | - | 0 | Data quality | Library |
| Recently changed bank accounts | Medium | Partner bank accounts created or modified recently | Changed in the last (days) (30) | 0 | Fraud prevention, Data quality | Library |
| Active vendors without bank account | Low | Vendors with bills in the last 90 days but no bank account on file | - | 0 | Fraud prevention, Data quality | Library |

## Access & SoD

| Control | Risk | What it checks | Setting (default) | Allowed | Frameworks | |
|---|---|---|---|---|---|---|
| Users with administrator rights | Medium | Internal users in Settings / Administration (fails above tolerance) | - | 2 | SOX / COSO internal control, Access security |  |
| SoD: can purchase and pay | High | User is Purchase Administrator and Accounting Administrator | - | 1 | SOX / COSO internal control, Access security |  |
| SoD: can sell and credit | Medium | User is Sales Administrator and Accounting Administrator | - | 1 | SOX / COSO internal control, Access security |  |
| Dormant user accounts | Low | Active internal user without login in the period | Inactive for (days) (90) | 0 | Access security |  |
| Users without two-factor authentication | Medium | Internal user with 2FA not enabled | - | 0 | Access security |  |
