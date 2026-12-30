# Global Search

A Prisma Consulting app for Odoo 20. Questions: info@prismaconsults.com

Global Search is one search window for everything in Odoo, Community or Enterprise. Press **Ctrl+K** on any screen, type what you remember, and open the record or act on it from there. Before you type anything, it shows the work that's waiting for you.

It needs only the standard Base and Web modules, and it sets itself up for the apps you have installed. On Enterprise, the small **Global Search: Enterprise Home Screen** module installs by itself so that typing on the home screen opens the search.

## Contents

- [Open the search](#open-the-search)
- [The start screen](#the-start-screen)
- [Search](#search)
- [Cards](#cards)
- [Create a record](#create-a-record)
- [Find a menu](#find-a-menu)
- [Keyboard](#keyboard)
- [Phone and dark mode](#phone-and-dark-mode)
- [Your own preferences](#your-own-preferences)
- [Settings for administrators](#settings-for-administrators)
- [Synonyms and Search Analysis](#synonyms-and-search-analysis)
- [Access and privacy](#access-and-privacy)
- [Speed](#speed)
- [Install, upgrade, remove](#install-upgrade-remove)
- [If something looks wrong](#if-something-looks-wrong)
- [What it doesn't do](#what-it-doesnt-do)

## Open the search

| Do this | To |
|---|---|
| Press **Ctrl+K** (Cmd+K on a Mac) | Open the search on any screen |
| Click the magnifier at the top | Open it with the mouse or on a phone |
| Press **/** outside a text field | Search only apps and menus |
| Press **Esc** | Close it and return to your work |

## The start screen

The start screen lists your previous searches, the records you viewed last, and the work that's waiting.

- **Previous searches** follow you to other devices. The star keeps one at the front, the cross removes it.
- **Recently viewed** shows the records you opened last.
- **Mine / Team / All** decides whose work the tiles count. Odoo remembers your choice.

### Period

The list beside **Mine / Team / All** chooses the days for the whole window: recently viewed records, tiles, key figures and every search. It offers days, months, quarters, years, fiscal quarters, fiscal years and custom dates. Odoo remembers your choice.

- Fiscal years start as defined in **Fiscal Years (Grouping)**, or else in the accounting settings.
- Tiles go by the date that makes the work late, such as the due date of an invoice. A manufacturing order is late when its deadline has passed or, if it has none, its planned end.
- Contacts and products have no date, so they're always found.
- A date you type, such as `march 2026`, wins over the period.

### Work that's waiting

Each tile shows how many records there are, what they're worth and how old the oldest one is. Click it to open exactly those records, oldest first.

| Heading | What it counts |
|---|---|
| Awaiting Approval | Purchase orders, expenses, time off and requests of the Approvals app that you can approve |
| Overdue Operations | Deliveries, receipts, manufacturing orders, tasks, helpdesk tickets past their SLA, maintenance requests and activities |
| Overdue Financials | Customer invoices, vendor bills and payments |
| Reconciliation and Closing | Bank transactions, payments, invoices, bills and journal items that aren't reconciled; drafts and entries to review of past months; months and fiscal years that aren't closed; closing tasks, if your Odoo has them |
| Needs Attention | Quotations that expire within three days |

A tile appears only when its app is installed, your access rights allow it and there's something to do. Overdue payments and the closing tiles are for people with accounting access.

### Mine, Team and All

| Tile | Mine | Team |
|---|---|---|
| Invoices, quotations | You're the salesperson | The sales teams you lead or belong to |
| Vendor bills, receipts | You're the buyer | People who report to you |
| Deliveries, manufacturing | You're the responsible person | People who report to you |
| Tasks, tickets, maintenance, activities | They're assigned to you | They're assigned to people who report to you |
| Approvals | You can approve it | People who report to you can approve it |
| Payments, reconciliation, closing | Everything | Everything |

"+ 3 unassigned" on a tile means that three records have nobody's name on them. Click it to see them.

### Key figures

People with accounting access also see figures from posted entries up to today: **Profit and Loss**, **Financial Position** and **Cash and Debts**. Aged Receivables and Aged Payables can be switched on. A click opens the full Odoo report for the same dates.

## Search

Type any part of what you remember. Every word must match, in any order and across fields. The exact number comes first, then names that start with your text, then text anywhere in the record.

| Type | To find |
|---|---|
| `brightwater` | Contacts and documents with that name |
| `4155550142` | The contact with that phone number |
| `so 27`, `inv 8`, `po 12` | That document, however its number is written |
| `"large desk"` | That exact phrase |
| `desk -metal` | Desks, but without the word metal |
| `2924` | Documents with that amount, in any currency |
| `over 5k`, `100..900`, `between 100 and 900` | A range of amounts |
| `24/12/2026`, `last Friday`, `yesterday` | Documents of that day |
| `last 7 days`, `this month`, `march 2026` | Documents of that period |
| `is:draft`, `by:mitchell` | A status, or the person in charge |
| `brightwater last month` | A mix of these |

### Amounts

You don't need a currency sign. Each document is compared in its own currency, and nothing is converted. A line above the results says how your text was read.

### Dates

A date such as 3/4/2026 is read in the date format of your company's language. If that finds nothing, day and month are tried the other way around.

### Questions

Global Search knows more than 180 questions in plain words, for the apps you have installed. Type `orders to invoice`, `my tasks` or `products out of stock` and you get exactly those records. Add a name or a period to narrow it down: `unpaid bills azure`, `overdue invoices this month`. If nothing matches, the answer stays empty. You never get other records in its place.

These questions come as standard. Most of them can be worded in more than one way, and an administrator can change the words, switch a question off or add new ones under **Settings > Global Search > Configure Questions**.

| App | Questions |
|---|---|
| Sales, subscriptions, rental | `draft quotations`, `sent quotations`, `open quotations`, `expired quotations`, `my quotations`, `confirmed orders`, `my orders`, `orders to invoice`, `orders to upsell`, `orders to deliver`, `partly delivered orders`, `late orders`, `cancelled orders`, `active subscriptions`, `paused subscriptions`, `churned subscriptions`, `subscriptions ending soon`, `rentals to pick up`, `rentals to return`, `late rentals` |
| CRM | `open opportunities`, `my opportunities`, `open leads`, `unassigned leads`, `high priority opportunities`, `overdue opportunities`, `opportunities closing soon`, `won opportunities`, `lost opportunities` |
| Invoices and bills | `draft invoices`, `unpaid invoices`, `partly paid invoices`, `paid invoices`, `invoices due soon`, `invoices not sent`, `my invoices`, `cancelled invoices`, `credit notes`, `open credit notes`, `draft bills`, `unpaid bills`, `partly paid bills`, `paid bills`, `bills due soon`, `cancelled bills`, `vendor credit notes`, `draft journal entries`, `draft entries of past months`, `entries to review` |
| Payments | `customer payments`, `vendor payments`, `draft payments`, `payments in process`, `overdue payments`, `unreconciled payments` |
| Assets | `running assets`, `draft assets`, `closed assets` |
| Loans | `running loans` |
| Purchase | `draft rfqs`, `sent rfqs`, `open rfqs`, `late rfqs`, `confirmed purchase orders`, `my purchase orders`, `purchase orders to bill`, `purchase orders to receive`, `late purchase orders`, `purchase orders not acknowledged`, `cancelled purchase orders` |
| Deliveries and receipts | `open deliveries`, `ready deliveries`, `waiting deliveries`, `completed deliveries`, `open receipts`, `completed receipts`, `internal transfers`, `open transfers`, `late transfers`, `draft transfers`, `open backorders`, `customer returns`, `vendor returns`, `my transfers`, `unassigned transfers` |
| Lots | `expired lots`, `lots expiring soon` |
| Scrap | `scrapped products` |
| Products | `products out of stock`, `products in stock`, `negative stock`, `stock shortage`, `products without a barcode`, `products without a reference`, `favorite products`, `archived products` |
| Manufacturing | `draft manufacturing orders`, `open manufacturing orders`, `manufacturing orders to start`, `manufacturing orders in progress`, `manufacturing orders to close`, `ready manufacturing orders`, `manufacturing orders waiting for components`, `finished manufacturing orders`, `cancelled manufacturing orders`, `my manufacturing orders` |
| Work orders | `open work orders`, `ready work orders`, `work orders in progress`, `blocked work orders`, `late work orders` |
| Quality checks | `quality checks to do`, `failed quality checks`, `passed quality checks` |
| Quality alerts | `open quality alerts` |
| Maintenance | `open maintenance requests`, `preventive maintenance`, `corrective maintenance`, `blocked maintenance`, `unassigned maintenance` |
| Repairs | `open repairs`, `repairs to start`, `late repairs`, `finished repairs` |
| Tasks | `my tasks`, `open tasks`, `unassigned tasks`, `tasks due soon`, `tasks without a deadline`, `high priority tasks`, `tasks with changes requested`, `waiting tasks`, `approved tasks`, `finished tasks`, `cancelled tasks` |
| Projects | `my projects`, `projects on track`, `projects at risk`, `projects off track`, `projects on hold`, `late projects` |
| Helpdesk | `my tickets`, `open tickets`, `unassigned tickets`, `urgent tickets`, `closed tickets` |
| Expenses | `draft expenses`, `expenses to approve`, `approved expenses`, `refused expenses`, `paid expenses` |
| Time off | `time off to approve`, `my time off`, `approved time off`, `upcoming time off`, `refused time off` |
| Allocations | `allocations to approve` |
| Employees | `employees off today` |
| Recruitment | `open applications`, `unassigned applications`, `hired applicants`, `refused applicants` |
| Approvals | `requests to approve`, `my requests`, `approved requests`, `refused requests` |
| Calendar | `upcoming meetings`, `my meetings` |
| Sign | `documents to sign`, `signed documents`, `expired signature requests` |
| Planning | `draft shifts`, `open shifts` |
| Fleet | `vehicles to renew`, `vehicles with an expired contract` |
| Events | `upcoming events`, `past events` |
| Contacts | `all customers`, `my customers`, `all vendors`, `customers without a salesperson`, `customers without an email`, `contacts without a phone number`, `archived contacts` |

### Spelling mistakes

If nothing matches as typed, the search widens step by step: all document types, corrected spelling, then the closest matches. A line at the top says so each time.

### Notes and attachments

Messages and log notes are searched too, and the passage is shown. Attached files are found by their name and description, not by the text inside them.

### Narrow the results

If more was found than fits on the screen, **View all** opens the complete list. To narrow it down, click a document type above the list, choose a [period](#period), or open **Filters** to pick the person responsible.

## Cards

An exact match opens a card, so you often don't need to open the record.

### Sales and purchase orders, invoices, transfers

The card shows the lines and the transaction flow from order to delivery, invoice and payment. You can open, print or email the document from here, and register the payment of an invoice.

### Contacts

Phone, email and address, the number of quotations, orders, invoices and open deliveries, and what's overdue.

### Products, lots and packages

Quantity on hand, location, expiry date, and the latest receipts, deliveries and manufacturing orders. Scanning a barcode into the search opens the same card.

## Create a record

Type a shortcut and a plus sign: `so+` for a quotation, `inv+` for an invoice, `po+` for a request for quotation. You see only what you're allowed to create.

In their preferences everyone can choose another sign or word, or a key instead: Enter, Shift, or Shift + Enter after the shortcut.

## Find a menu

Start with **/** to search apps and menus.

## Keyboard

| Key | Does |
|---|---|
| Up, Down | Move through the results |
| Enter | Open the result |
| Ctrl+Enter or Ctrl+Click | Open it in a new tab; the search stays open |
| / | Search menus |
| Esc | Close |

## Phone and dark mode

On a phone the search fills the screen. Each result shows its number, amount, customer, status and date without cutting anything off. Swipe through earlier searches and filters, tap a phone number or email on a contact card to call or write, and tap the arrow at the top left to close. It also follows Odoo's light or dark theme.

## Your own preferences

Click your picture at the top right, then open your preferences. Under **Global Search** you choose how to create a record and which reports are on your start screen.

**Configure Reports** opens your own list. Switch reports on or off, drag them into order, rename them, or add any Odoo report you have access to. **Restore Defaults** returns to the company's list.

## Settings for administrators

Open **Settings > Global Search**.

| Setting | What it does |
|---|---|
| Tiles | The work on the start screen: which tiles, whose work, which date, how many days overdue, which icon |
| Financial Reports | The reports on the start screen, until people choose their own |
| What Is Searched | The kinds of records people can find, and how |
| Questions | What people can type in words, such as "overdue invoices" |
| Create a Record from the Search | The way to create a record, until people choose their own |
| Number of Results | When a search starts, and how much it shows |
| Synonyms | Words that mean the same in your company, tried when a search finds nothing |
| Search Analysis | Count what people search, without saying who; switch off here |
| Ask for Help | The email address the Ask for Help button writes to |

### Search providers

A provider makes one kind of record searchable. The module creates them for the installed apps, and for most apps you add later within a few minutes. **Discover Apps** on a provider does it right away.

Open a provider to change its shortcuts, the number of results, the logo (picked from the installed apps) or whether new records can be created.

- **Search and display fields**: which fields are searched, how strictly, how much a match counts, and where the field appears in the results.
- **Attachment metadata**: whether the names of attached files are searched.
- **Related records**: what the card links to.
- **Company overrides**: switch it off, or change the limit, for one company.

Upgrades don't overwrite a provider you've changed. **Reset to preset** brings the original back.

### Tiles and questions

Under **Tiles** you find every tile of the start screen, and under **Questions** what people can type in words. Switch one on or off in the list, drag it into order, or open it to move it to another heading or change its conditions. **New** adds your own.

On each rule you can also choose its **Icon** and what it's based on. The icon comes from a list with pictures: the logo of an installed app, or a symbol such as a truck or a clock. Left empty, the tile has the logo of its app.

- **Assigned To Field**: the person who counts for Mine, Team and unassigned, for example the assignee, the salesperson or a field of your own. Left empty, it's the usual person of the document.
- **Date Field**: the date that has to pass, for example the due date or the planned date. It also decides the age and the order of the list.
- **Days Overdue**: 1 counts from the day after that date, 5 from the fifth day. 0 also counts what was due earlier today, for dates with a time.

A question that came with a tile, such as "overdue tasks", follows the date and days you set on the tile. The built-in checks, such as payments and period closing, keep their own rules; overdue manufacturing orders can be changed.

### Help with a tile or question

Can't find the tile or the question you need? **Ask for Help** is above both lists and in each rule. Write what you'd like to see, and an email opens in your own mail program, addressed to the **Help Email** in Settings (info@prismaconsults.com until you change it). You read it and send it yourself; nothing goes out on its own. You can also type **help** in the search: Ask for Help comes first. Only administrators can write this way. Anyone else who types it is told to ask their administrator.

### Limits

Under **Results**:

| Setting | Default | Meaning |
|---|---:|---|
| Characters Before It Searches | 2 | Fewest characters before it searches |
| Results in One Search | 25 | Most results in one search |
| Results of One Kind | 10 | Most results of one kind, such as invoices |

## Synonyms and Search Analysis

The app has its own menu, **Global Search**, for administrators: **Search Analysis**, and under **Configuration** the Settings, What Is Searched, Synonyms, Questions, Start Screen Tiles and Financial Reports.

**Synonyms** are words that mean the same in your company, such as *client* and *customer*, or *PO* and *purchase order*. When a search finds nothing as typed, it is searched again with each synonym, and the result says so: *Showing results for "customer", which means the same as "client"*. It works both ways.

**Search Analysis** counts the search people stopped at (not every letter they typed), how often, and how many results it found, without saying who searched. It opens on **Found Nothing**: each of those has an **Add a Synonym** button that opens the synonym with the word filled in, and **Try Again** shows what the search finds now. Graph and pivot views show the trend. Switch it off in Settings under **Search Analysis**; lines older than 180 days are removed.

When nothing is found and Odoo's AI app is installed, its **Ask AI** line is offered under the "No results" hint.

## Access and privacy

- Every search runs as the signed-in user, with Odoo's own access rights, record rules and selected companies. There's no second list of permissions.
- Figures are shown only to people with accounting access. The Invoicing role isn't enough.
- Nobody finds a note or a file on a record they can't open.
- Previous searches are private, even from administrators. Search Analysis keeps what was searched, never who searched it.
- Nothing is sent to an outside service.

## Speed

We measured it with one to three million main records, on 4 processor cores and with one person searching.

| Search | Time |
|---|---:|
| Email address, order number or invoice number | 0.25 seconds or less |
| Phone number | about 0.5 seconds or less |
| Start screen | 1 second or less |

A word that's in tens of thousands of records can reach the 0.7 second limit. You then get the best matches so far and a notice.

## Install, upgrade, remove

1. Add both folders (prisma_global_search and prisma_global_search_enterprise) to your Odoo 20 addons and update the apps list.
2. Install **Global Search** from Apps.
3. Press Ctrl+K.

The search indexes are built in the background within minutes of installing or upgrading, and people can keep working meanwhile. On a very large database the first searches are slower until then. This needs Odoo's scheduled jobs to be running. Removing the module also removes its indexes, its settings and the fields it added.

## If something looks wrong

| You see | Why, and what to do |
|---|---|
| A record isn't found | Check that you can open it in its app, that the right company is selected, and that its kind has an active provider |
| Documents app files aren't found | They have no provider at first. Add one for `documents.document` |
| No key figures | You need accounting access, and the reports must be switched on |
| A tile is missing | There's nothing to do in this view, or the app isn't installed. Try **All** |
| "Some areas were not fully searched in time" | The word is very common. Add another word, a date or a shortcut |
| People search a word that finds nothing | Open Search Analysis, filter Found Nothing, and add a synonym |

## What it doesn't do

It doesn't read the text inside files or search by meaning.

## More documentation

- [Technical reference](doc/technical_reference.md): security model, ranking, indexes, tests
- [How it's built](doc/module_documentation.md)

Prisma Consulting, info@prismaconsults.com. License: LGPL-3.

Based on Enterprise Search for Odoo 17 by Bay Forward (LGPL-3), ported to Odoo 20 and extended by Prisma Consulting.
