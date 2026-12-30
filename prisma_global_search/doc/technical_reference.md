# Global Search: technical reference

Global Search is a permission-aware record discovery and navigation layer for
**Odoo Enterprise**. It extends the native command palette so authenticated
users can find and open operational records without changing applications.

It is deterministic database search, not a semantic or external full-text search
engine.

## Auto-discovered starter providers

| Area | Odoo model | Default prefixes | Searchable metadata | Relationships |
|---|---|---|---|---|
| Sales | `sale.order` | `so`, `sale`, `quote` | Number, customer, customer reference | Deliveries and invoices |
| Accounting | `account.move` | `inv`, `bill`, `journal` | Number, partner, reference, payment reference | Configurable |
| Inventory | `stock.picking` | `wh`, `picking`, `delivery` | Transfer number, partner, origin | Configurable |
| Contacts | `res.partner` | `cust`, `contact`, `vendor` | Name, reference, email, phone, VAT | Authorized operational summary |
| Purchase | `purchase.order` | `po`, `purchase`, `rfq` | Number, vendor, partner reference, origin | Receipts and bills |
| Products | `product.product` | `p`, `item`, `product`, `sku` | Internal reference, barcode, name | None |
| Manufacturing | `mrp.production` | `mo`, `mrp`, `mfg` | Order number, product, origin | Source and finished moves |

Only `base`, `web`, and `web_enterprise` are required. A starter provider is
created only when its model exists in the live registry. Installing Sales,
Accounting, Inventory, Purchase, Products, or Manufacturing later is detected
by the scheduled discovery job or the **Discover Apps** button. Administrators
can add any installed, non-transient model; these starter presets are examples,
not hard-coded runtime providers.

## Ask for Help

`global.search.ask.help` is the window behind **Ask for Help** on the
tiles list, the questions list, the rule form and the word "help" in the search.
Only administrators (`base.group_erp_manager`, which Settings includes) may open it;
for anyone else the word "help" shows a line to ask their administrator. It sends nothing: its button returns the client
action `global_search_write_email`, which opens a `mailto:` link to the
`prisma_global_search.help_email` system parameter (default info@prismaconsults.com) with the text, the module version and the Odoo version. No customer data is
added to the email.

## Look and feel

Results use the columns, badges and colors of an Odoo list view, and follow the
light or dark mode of the database because every color comes from Odoo's own SCSS
variables. Each record shows the icon of the app it belongs to: a task shows
Project, a sales team shows CRM. Models whose module has no icon, such as analytic
accounts, use the app that works with them. To choose another icon, set **App
Icon** on the search provider; synchronization never replaces it.

## Security model

- Searches run as the authenticated user and respect model access rights and
  record rules.
- Provider records are revalidated before serialization.
- The only elevated read is of the module's own global limits in
  `ir.config_parameter`, so they apply to every user. Business data is never read
  with `sudo()`.
- Quick-create entries require create access.
- Attachment search is limited to metadata visible through `ir.attachment`
  access rules; it never uses elevated search privileges.
- Browser history stores only record identifiers, is scoped by database, user,
  and active-company set, expires after seven days, and is displayed only after
  server-side revalidation.
- Previous searches are stored per user in the database, so they follow the user to
  other devices. A record rule limits everyone, administrators included, to their
  own. The latest 50 are kept for up to 90 days, pinned ones until removed.
- JSON-RPC failures expose stable error codes, not internal exception messages. Every
  answer has `success`, `schema_version`, `request_id`, `duration_ms` and `error` beside its data.

## Keyboard and new tabs

- `/` opens the menu search, from any screen when no text field has the cursor and
  as the first character in the palette. Fast barcode scanner input is ignored.
- `Ctrl+Click` or `Ctrl+Enter` (`Cmd` on a Mac) opens a result in a new tab and keeps
  the palette open. It works on records, lists, menus, and the buttons inside cards.
- The start screen offers previous searches; the star keeps one at the front. A
  search is remembered when it found something and the palette is closed or a
  result is opened.

- How a record is created is a setting (**Settings > Global Search**), and
  everyone can choose their own in their preferences: type a sign or a word after the
  shortcut (`so+`, `so*`, `so new`), or press Enter, Shift, or Shift + Enter after `so`.
  With a key to press, `so+` keeps working. The footer of the search shows the way in use.
- The start screen shows only this module's sections. Odoo's own commands, such as
  activities, switching company or debug tools, are found by typing their name.

## Search behavior

Every word must match, in any order and across fields, so `azure desk` finds an
Azure record that mentions a desk. Exact and normalized references rank first,
then prefix matches, partner and secondary references, and contains matches.
Results are ranked across areas and each provider has its own result cap.

Queries understand:

| Type | To get |
|---|---|
| `inv 8`, `S-26`, `26` | The document number, however it is spelled or padded |
| `"large desk"` | The exact phrase |
| `desk -metal` | Matches without a word |
| `31750`, `31,750.00`, `amount:31750` (a sign or code such as `$` or `AED` is optional) | Sales orders, invoices, bills, purchase orders, payments and other records with that amount |
| `over 5k`, `>=500`, `100..900`, `between 100 and 900` | An amount range |
| `24/12/2026`, `12/24/2026`, `24-Dec-26`, `Dec 24`, `24th of December`, `last Friday`, `yesterday` | Documents of that day |
| `this month`, `last 7 days`, `since 1 Dec`, `march 2026`, `in 2026`, `1 Dec to 24 Dec` | A period |
| `is:draft`, `by:mitchell` | A status or an owner |
| `vendor bills this month`, `overdue invoices` | A configured intent, plus filters |
| `so+` | A new record; each user can choose another key than `+` |

Amounts are compared with the total, and exact ones also with the untaxed amount
and the amount due. A number without decimals includes the cents: `31750` finds
31,750.40. Each document is compared in its own currency and nothing is
converted, so one number finds that amount in every currency. A plain number of
one or two digits is only a document number. Dates such as `3/4/2026` follow the
date format of the company's language, set on the company's contact, as do the
dates in the results. Without one the user's language decides. Decimal
separators follow the user's language. A notice above the results says how an
amount or date was read, with the month in letters. If a date finds nothing, day
and month are tried the other way around. Text that may also be a name or a
number, such as `dec20`, `20122026`, `3/4` or `june`, is searched as text first
and read as a date if that finds nothing; `in june` is always a date. Dates
chosen under **Filters** are searched on the server, not only among the rows on
screen.

If nothing matches as typed, the engine retries in steps: without the shortcut's
document type, across all areas, with corrected spelling, then with the closest
partial matches. Each retry shows a notice, so a looser result is never passed
off as an exact one. Strict intents such as `overdue invoices` are not widened.

Each area is asked for at most 1,001 matches, without an order, so PostgreSQL can always
use its indexes; the newest are picked from those. Only when an area has more than 1,000
does it read the newest from the end of the table, which then takes a moment. Results are
ranked first, and only those on screen are formatted and sent.

Queries are time-boxed in PostgreSQL. An area that runs out of time keeps what it
already found, does not break the others, and is named in a notice.

Document details and relationship chains are loaded only for an exact unique
document match or an explicit detail request.

Log notes, messages and emails in the chatter are searched too. A record found that
way ranks below records whose own fields match, and shows the passage. Tracked
changes and other automatic messages are left out, and nobody finds a note on a
record they cannot open.

Attachment search covers filename, description/name metadata, MIME metadata
where available, and the linked authorized business record. It does not inspect
binary contents.

## Configuration

Runtime settings are stored in `ir.config_parameter`:

| Parameter | Default | Valid range |
|---|---:|---:|
| `prisma_global_search.min_query_length` | 2 | 1–20 |
| `prisma_global_search.max_results` | 25 | 1–100 |
| `prisma_global_search.max_results_per_provider` | 10 | 1–50 |
| `prisma_global_search.timeout_ms` | 700 | 100–10,000 |
| `prisma_global_search.slow_query_ms` | 500 | 100–10,000 |
| `prisma_global_search.zero_query_ttl` | 30 | 0–3,600 |

Each provider controls its model, aliases, result limit, quick creation,
presentation family, icon, attachment metadata fields, and company-specific
enablement. Each field independently controls whether it is searched, its
exact/prefix/contains stages, ranking weight, and display role (reference, title,
subtitle, contact, amount, currency, date, status, or owner). Relationship paths
and reverse relationships are validated before they can be saved. Natural-language
intents and **Needs Attention** cards use a safe rule builder; arbitrary Python
or domain-expression evaluation is not supported.

### Needs Attention

Each tile of the start screen says how much work is waiting, what it is worth and
how old the oldest item is, and opens exactly those records, oldest first.

| Heading | Items |
|---|---|
| Awaiting My Approval | purchase orders, expenses, time off, requests of the Approvals app |
| Overdue Operations | deliveries, receipts, manufacturing orders (past their deadline, or past their planned end if they have none), open tasks past their deadline, open tickets past their SLA deadline, maintenance requests scheduled before today, activities due before today |
| Overdue Financials | customer invoices, vendor bills, payments (draft, or not reconciled since before today) |
| Reconciliation and Closing | unreconciled bank transactions, payments, invoices, bills and manual journal items; drafts and unreviewed entries of past months; months and fiscal years with entries after the lock date; closing tasks, if your Odoo has them |
| Needs Attention | expiring quotations |

**Mine / Team / All** at the top applies to every tile and is remembered per user.
It only narrows what the user's access rights and selected companies allow.

| Tile | Mine | Team |
|---|---|---|
| Customer invoices, quotations | the user is the salesperson | the sales teams the user leads or is a member of |
| Vendor bills | the user is the buyer on the bill, or on its purchase order if the bill names nobody | the same for people who report to the user |
| Receipts | the user is the buyer; without a purchase order, the responsible | the same for people who report to the user |
| Deliveries, manufacturing orders | the user is the responsible | people who report to the user |
| Tasks, helpdesk tickets, maintenance requests, activities | assigned to the user; a task counts for each of its assignees | assigned to people who report to the user |
| Approvals | the user can approve it, as Odoo decides | people who report to the user can approve it |
| Payments, reconciliation and closing | everything | everything |

People report to a user directly or through others, by the manager on the employee
form; the user's own work is not part of it. *+ 3 unassigned* opens the records
without a responsible person. A tile without work in this scope leads to *All*, and
is hidden when there is none there either. Approvals are shown only to people who
approve something.

Values are in the currency of the current company at today's rate: the amount still
open for invoices, bills, payments and bank transactions (credit notes reduce it),
the total of orders and expenses, and the untaxed value of what is still to be
delivered or received. Goods without an order count at sales price (deliveries) or
cost (receipts). Manufacturing orders, time off, approval requests, journal items
and closing tiles have no value. Neither has a tile with prices the user may not see,
with more than 1,000 transfers, payments or bank transactions, or that takes too long
to add up. Odoo totals the rows on screen, so a list opens 500 rows at once.

The open amounts are fields that the module adds to invoices, payments, bank
transactions and transfers as soon as Accounting or Inventory is installed. Neither
app is required, and uninstalling the module removes the fields.

Overdue payments and the closing items are shown to accounting users only. The whole
section stops at two seconds. Switch items off, reorder them or change their heading
under *Settings > Global Search > Configure Tiles* and *Configure Questions*.
The standard questions are data in `models/question_presets.py`; one is added when its app
and fields exist and is never overwritten. When several phrases match, the longest decides. A rule also has an *Assigned To Field* (`owner_field_id`,
any stored field with users), a *Date Field* (`date_field_id`) and *Days Overdue*
(`days_overdue`). They decide Mine and Team, which records are late, their age and the
order of the list. Changing the date or the days of a tile changes its typed question
too (`<key>_intent`). The built-in checks ignore them, except overdue manufacturing.
A user who may not read a chosen field doesn't see the tile. The *Icon* (`icon`) is a
symbol or the logo of an installed app, picked from a list; empty means the
logo of the rule's own app. The `global_search_icon` widget is the picker, with the
option `kind` set to `app`, `symbol` or `all`.

### Products, lots and packages

A product, lot or serial number, package or transfer that matches exactly, for
example a scanned barcode, opens its card. Several matches show a list. The card has
the product, the quantity on hand, its location, the expiry date if used, and the
latest receipts, deliveries and manufacturing orders.

### Financials

Below it, the reports chosen under **Settings > Global Search > Configure
Reports**: switch them on or off, reorder and rename them.
Cards show figures from posted entries up to today. *Another report of Odoo* adds a
tile for any report, for example the cash flow statement of Odoo Enterprise.

Those are the reports people start with. Everyone can set up their own under their preferences,
**Global Search > Configure Reports**, from the reports their access
rights allow; from then on the settings
no longer change what they see, until they choose *Restore Defaults*.

| Card | Figures | Opens |
|---|---|---|
| Profit and Loss | revenue, cost of revenue, expenses and net profit, this month and since the start of the fiscal year | the report of Odoo Enterprise, or the journal items by account |
| Financial Position | assets, liabilities, working capital, equity | the balance sheet of Odoo Enterprise, or the journal items by account |
| Cash and Debts | bank and cash, what customers owe and how much is overdue, what is owed to vendors | the accounting dashboard |
| Aged Receivables, Aged Payables (off at first) | open amounts by days late | the report of Odoo Enterprise, or the journal items by partner |

The reports of Odoo Enterprise open on the dates of the card, whatever dates they were last
used with. The journal items are only for databases without those reports.

Only users with accounting access see figures: Administrator, or the read-only and
full accounting features. The Invoicing role does not. Several selected companies
are added up in the currency of the current one, at today's rate and without
removing what they owe each other. A tile for another report is shown to everyone who
has its menu. There is no separate access list: the rights of the user decide.

Search results include a localized, field-permission-checked match explanation.
The matched span is highlighted in a visible reference, partner, amount, date,
or status cell; matches in fields not shown in the row get a short **Matched on**
line. Amounts are searchable through the field with the **Amount** role; an app that
was discovered automatically uses its standard amount and date fields. Match snippets are bounded and rendered as escaped text.

Preset synchronization is non-destructive. Once an administrator changes a
preset, later preset releases skip it unless **Reset to preset** is chosen.
When another business app is installed, Global Search discovers its
menu-accessible record models after Odoo rebuilds the registry. A scheduled
five-minute retry covers command-line and Odoo.sh installs; upgrading this
release also backfills apps already installed. Generic providers are enabled
with conservative search/display defaults and can be adjusted or disabled by
an administrator. Internal, configuration, report, transient, and child-line
models are not registered automatically.

## PostgreSQL acceleration

The module enables `pg_trgm` during installation when the database user may do so.
Selective GIN trigram indexes are then created for text-compatible reference and
name columns that no index serves yet. An index of Odoo that was built before
`unaccent` was enabled serves no search, so it gets one beside it. Discovered areas get
indexes once their table has 10,000 rows. With `--unaccent`, they are built
on `unaccent()`, which PostgreSQL allows only if that function is IMMUTABLE; the
log says so when it is not. The indexes are removed on uninstall. Translated JSONB columns and other unsupported types
are skipped. Any optional-index failure is isolated and can never block module
installation. Without `pg_trgm`, search remains functional and logs a diagnostic
warning.

The scheduled job *Global Search: discover installed apps* finds out which indexes
are missing. They are built right after it with `CREATE INDEX CONCURRENTLY`, one at a
time, so nobody has to wait to save a record. The job runs once a day, and also after an
app is installed or removed and after a change to what is searched. An index that an
interrupted build left invalid is built again.

Measured with one to three million main records on 4 cores, with one person searching:
an email address, an order number or an invoice number takes a quarter of a second or
less, a phone number about half a second or less, and the start screen one second or
less. A word that is in tens of thousands of records reaches the time limit.

## Installation and testing

1. Install the module on Odoo Enterprise.
2. Open Settings → Global Search → Configure Search Providers and verify
   the installed apps discovered for this database.
3. Review the server log for the `pg_trgm` diagnostic.
4. Configure global limits under Settings, then tune provider fields and rules.
5. Run Odoo tests:

```bash
./odoo-bin -d enterprise_search_test -i prisma_global_search \
  --test-enable --test-tags /prisma_global_search --stop-after-init
```

Integration setup, registry, and fixture failures intentionally fail the test run;
they are never converted into skipped tests. `tests/test_search_engine_quality.py`
covers retrieval, ranking, fallbacks, record rules, and time limits against the
real ORM.

## Non-goals

This release does not provide OCR, file-content extraction, semantic/vector
search, Elasticsearch/OpenSearch integration, Odoo
Community support.

## Compatibility

- Odoo Enterprise, the version the module's own version number starts with
- PostgreSQL supported by that Odoo version
- Technical module name remains `prisma_global_search`
- License: LGPL-3


## Odoo 20

- Owl 3: components declare `props = useProps({...})`, keep state in `proxy()`, refs
  are `signal.ref()`, templates read everything through `this.`, sub-templates get
  their values as `t-call` attributes, and command providers take the env from
  `useEnv()`.
- Icons are Odoo 20's Material Symbols (`<i class="oi" data-icon="..."/>`). Stored
  icon names keep the Font Awesome keys (`fa-truck`); `static/src/js/icons.js` maps
  each to a symbol of Odoo's font.
- Access rights and record rules are rows of `security/ir.access.csv` (`ir.access`).
- The Enterprise home screen patch lives in `prisma_global_search_enterprise`
  (auto-installed with `web_enterprise`), so the main module runs on Community.

## Synonyms and statistics

`global.search.synonym` holds a word and a comma-separated list of words that mean
the same. `_alternatives(tokens)` returns other token lists (single words or whole
phrases, both ways). `_search_with_fallbacks` tries them after the date readings
and before spelling correction, and reports a `corrected` notice.

`global.search.stat` has no user: one line per folded query, company and day, with
`times`, `found` and `answered_as`. The web client sends `found` with the
`remember` call of the history route, or a `note` call for a search that found
nothing (those are not offered again as previous searches). Administrators only;
`ir.config_parameter` `prisma_global_search.keep_statistics` switches it off;
autovacuum removes lines after 180 days.
