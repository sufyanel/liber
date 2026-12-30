# Global Search: how it works

One search window for the whole of Odoo Enterprise. It opens over any screen with
Ctrl+K, with `/`, from the search icon or from the home screen, and closes with Esc.
The user guide is the [README](../README.md); details are in the [technical reference](technical_reference.md).

## From the typed text to the answer

1. **Read what was typed.** Words, a shortcut (`so 27`), a number, an amount, a date or
   a question (`overdue invoices`).
2. **Look in every app the user may open**, as that user and in the selected companies.
   Each app has a time limit, so a slow one can't hold up the others.
3. **Widen only if nothing was found:** all document types, corrected spelling, closest
   matches. Each step shows a notice. A question is never widened.
4. **Rank everything together:** the exact number first, then names that start with the
   text, contacts, and text anywhere in the record.
5. **Show a card or a list.** One exact match opens its card; several make a list.

## Where things are

| Path | What it does |
|---|---|
| `models/search_manager.py` | Runs a search: reading, time limits, ranking, cards |
| `models/query_interpreter.py` | Questions such as `overdue invoices` |
| `models/configured_provider.py` | Searches one model with the configured fields |
| `controllers/` | The routes the browser calls |
| `static/src/js`, `xml`, `scss` | The search window, on top of Odoo's command palette |
| `hooks.py` and the upgrade scripts | Search indexes, installation, upgrades, removal |

## Installing, upgrading and other apps

- Installing looks at the apps in the database and sets up a provider for each. Apps
  installed later follow, usually within minutes; removed apps take theirs with them.
- Search indexes are built in the background by the scheduled job, without holding up
  anyone who saves a record. The job must be able to run.
- Removing the module removes its indexes, its settings and the fields it added.
- `documents.document` has no provider by itself; add it under *Search Providers* if needed.
