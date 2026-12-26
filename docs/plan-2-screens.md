# Invoice intake, plan 2: the API and the four screens, no AI

> **For agentic workers:** use superpowers:subagent-driven-development or superpowers:executing-plans, task by task.

**Goal:** `invoice-intake serve` opens a web page where someone drops CSV files, sees what stopped and why, puts it right, and loads or rejects it.

**Architecture:** FastAPI on top of the plan 1 code. Correcting and suggesting a layout are pure functions. A person's decision runs the same checks and the same transaction as a file does. The page only shows what the API says and decides nothing.

**Tech:** FastAPI, uvicorn, React 19 and Vite in plain JSX, Vitest. Same versions and folder layout as Bug-Triage.

**Spec:** [design.md](design.md), mainly "What a person may do", "Safe to run twice" and "Screens".

## Rules for every task

- Everything in plan 1's rules still holds. No model, no paid calls, no network at run time.
- Test first. One commit per task.
- The server listens on `127.0.0.1` only, because there is no sign-in. It refuses other host names, and refuses writes from another website's page.
- Error answers are one plain sentence. They never contain a stack trace, SQL or bank details.
- Words on screen are for an office worker. No reason codes, no jargon.
- Soft, welcoming and in light and dark. Works with a keyboard, at phone width, and never by colour alone.

## Decisions made here

1. **You accept what you see.** Loading sends the corrections and the exact list of reasons being accepted. The server checks again. If the reasons are not the same any more, word for word, nothing loads and the new ones are shown. So accepting a price can never cover a different price.
2. **Accepting new bank details covers that one invoice.** The details on file stay as they are, so the next invoice stops too. This is the check that guards against fraud.
3. **Accepting "same number, different content" replaces the first invoice.** The first one stays, marked as replaced.
4. **What was read is never changed.** Each decision adds a row saying what changed, from what, to what, the note and the time. There is no sign-in, so it cannot say who.
5. **The file remembers the column map it was read with.** The app reads the original again to show where each value came from. If that no longer gives the same invoice, it says so and stops.
6. **A layout is only saved after someone sees it work.** The app suggests a map and shows the first three invoices read with it. It never guesses the date order when the file leaves it open.
7. **Lines can be corrected but not added or removed.** An invoice that needs that is rejected, and the carrier sends a new one.

## Files

| File | Job |
|---|---|
| `migrations/002_people.sql` | Decisions, and the map each file was read with |
| `src/invoice_intake/csv_reader.py` | Also says which row and column each value came from |
| `src/invoice_intake/correct.py` | Puts typed corrections into a reading |
| `src/invoice_intake/layout.py` | Suggests a column map |
| `src/invoice_intake/review.py` | Look at, load, reject or read again, one transaction each |
| `src/invoice_intake/store.py` | The new queries |
| `src/invoice_intake/api.py`, `web.py` | Routes, and serving the built page |
| `frontend/src/pages/` | `DropPage`, `PersonPage`, `DocumentPage`, `ProgressPage` |
| `frontend/src/components/`, `api.js`, `words.js`, `styles/` | Shared parts |

## The API

| Route | Does |
|---|---|
| `GET /api/carriers` | Id, name, and whether a layout is saved |
| `POST /api/files?carrier=&name=` | The body is the file, 5 MB at most. Returns its documents |
| `GET /api/files/{id}/original` | Downloads it exactly as it came |
| `GET /api/files/{id}/layout` | Column names, sample rows and a suggested map |
| `POST /api/files/{id}/layout/preview` | The first three invoices read with a given map. Saves nothing |
| `POST /api/files/{id}/read-again` | Saves the map or changes the carrier, then reads the file again |
| `GET /api/documents` | Everything waiting for a person |
| `GET /api/documents/{id}` | Values, where they came from, the reasons now, and past decisions |
| `POST /api/documents/{id}/check` | The reasons with these corrections. Saves nothing |
| `POST /api/documents/{id}/load` | Loads it, or returns what still stops it |
| `POST /api/documents/{id}/reject` | Rejects it. A note is required |
| `GET /api/progress` | Counts by outcome and carrier, and the top reasons |

`404` for something that is not there, `409` when it changed or was already decided, `413` for a file that is too big, `422` for input that makes no sense.

## Tasks

### 1. Where each value came from
`Reading` gains `rows: tuple[int, ...]`, the row numbers in the file, header is row 1. `sources(reading, header, map) -> dict[str, tuple[int, int]]` gives row and column for each field. Field names are the ones reasons already use: `total`, `line 2 amount`, `line 2 shipment`, `line 2 description`.
Migration 002: `files.column_map jsonb` (filled in for files already there), `files.attempt`, `documents.attempt`, and `decisions(document_id, action, changes jsonb, accepted jsonb, note, decided_at)`. Counts use each file's latest attempt.

- [x] Tests: two invoices with mixed rows and a blank row between them give the right row numbers; a total that appears only on an invoice's second row points at that row; a field with no column has no source
- [x] Tests: a database from plan 1 with files in it migrates and keeps every row; the plan 1 score does not change
- [x] Implement, commit

### 2. Correcting
`apply_corrections(reading: Reading, corrections: dict[str, str]) -> Reading`. Dates are typed as `2026-04-03` and amounts with a decimal point, whatever the carrier uses. A correction clears the reading problem on that field. An unreadable correction leaves a problem on it.

- [x] Tests: correcting an unreadable total clears that problem and only that one; a correction that cannot be read gives `bad_value` on its field; an empty correction means missing, except for bank details and descriptions; an unknown field, or line 9 of 2, raises `ValueError`; the reading passed in is unchanged
- [x] Test: after shifted columns, fixing one field brings back `missing_field` for each of the others
- [x] Implement, commit

### 3. A person decides
`look(conn, document_id, today) -> Detail`, `load_reviewed(conn, document_id, corrections, accepted, note, today) -> Result`, `reject(conn, document_id, note)`. `Result` is either a decision or the reasons that still stand. Raises `Conflict` for one that is not waiting any more.
Loading locks the carrier first, then the document, the same order as `load_file`.

- [x] Tests: accepting exactly the reasons shown loads it; one reason too few loads nothing; a reason with `may_accept = False` can never be accepted; accepting without a note is refused
- [x] Tests: a price accepted at 120 and then corrected to 150 is refused with the new reason; the bank details on file are the same after accepting new ones
- [x] Tests: a replacement leaves one active invoice and marks the first; an earlier copy that was loaded meanwhile makes this one a duplicate; what was read is the same before and after
- [x] Test: a shipment billed by another invoice while this one waited shows as already billed when it is opened
- [x] Tests: two people loading the same document at once give one invoice, and the second is told it was already decided; an error halfway leaves no trace; if the original no longer reads the same, nothing loads
- [x] Implement, commit

### 4. New layouts
`suggest(data: bytes) -> Suggestion(header, sample_rows, map, unsure: tuple[str, ...])`, and in `review.py` `preview_layout(...)` and `read_again(conn, file_id, attempt, carrier_id, column_map | None, today)`. Delimiter is one of `,` `;` tab `|`. Encoding is UTF-8 or Windows-1252. Column names come from a word list in code, in English, German and Dutch.

- [x] Tests: all three made-up layouts are suggested correctly from their files alone; two columns that could both be the total are left for the person and named in `unsure`; dates that could be read both ways leave the order unsure
- [x] Tests: reading again replaces the file's one stopped document in the counts and keeps the first attempt; a file that already produced invoices cannot be read again; a map that names a column twice or one that is not there is refused; the preview saves nothing
- [x] Implement, commit

### 5. The API
`create_app(url: str) -> FastAPI` with the routes above, and `invoice-intake serve --port 8010`.

- [x] Tests: each route once through a real database; each error status above; a file one byte over 5 MB is refused before it is stored; unknown JSON fields are refused
- [x] Tests: another host name, or a write with another site's `Origin`, gives 403; a database error gives one plain sentence with no document text in it; the original downloads byte for byte, as an attachment
- [x] Implement, write `docs/api.md`, commit. **First pull request**

### 6. The page's shell, and dropping files
Header, navigation, light and dark, shared styles, `api.js`, `words.js`. **Drop files:** pick the carrier, then drop or choose files. They go one at a time, and each lands under one of the four outcomes. Four example files are one click away, for demos.

- [x] Tests: three files where the second fails still show results for the first and third; dropping without a carrier asks for one and keeps the files; the same thing works with only a keyboard; a server that is off gives a plain message and a "Try again"
- [x] Implement, commit

### 7. Needs a person
Grouped by reason, most common first. A document with several reasons appears once, under its most common one, with the others named. Each row shows the carrier, invoice number, total and how long it has waited.

- [x] Tests: the order and grouping on a small set worked out by hand; an empty list has a friendly message; a document without a number still has a clear link
- [x] Implement, commit

### 8. One document
The original rows on one side, the fields on the other. Pointing at a field, or moving to it with the keyboard, marks the cell it came from. Under each field, its problem in plain words. Correct it, tick what you accept, write a note, then load or reject. For a file that did not match its layout, this page shows the suggested layout and the preview instead.

- [x] Tests: focus marks the right cell; the load button says what is still needed while something cannot be accepted; a correction checks again and shows the new reasons; if the document changed meanwhile, the typed values are kept and the page says so; leaving with unsaved changes asks first
- [x] Tests: `<img onerror>` in a description shows as text; with 300 lines the load and reject buttons stay on screen
- [x] Tests: a layout cannot be saved before its preview was shown, or while the date order is open
- [x] Implement, commit

### 9. How it is going, and the whole thing together
Counts by outcome, a small table by carrier, and the top reasons with the carrier behind most of each. Numbers and words, no chart library.

- [x] Tests: the counts add up to the documents; a carrier with nothing yet does not divide by zero
- [x] CI also tests and builds the page. The score from plan 1 still passes
- [x] In a real browser, on the demo data: drop a file, fix one, accept one, reject one, confirm a layout. At desktop and phone width, light and dark, with no console errors
- [x] README with two screenshots and the new steps. Commit. **Second pull request**, after a review by a fresh agent told to break it

## Watch for

- Two browser tabs open on the same document: the second is told it was already decided (task 3)
- A document that waited while its shipment was billed by another invoice: the page shows the reasons as they are now, not as they were (task 3)
- An invoice with 300 lines: the page stays usable, and the buttons stay in reach (task 8)
- Text in a file that looks like HTML: shown as text, never run (task 8)
- Double-clicking "Load": one invoice (task 3)

## Not in this plan

PDFs and emails, any model, sign-in, hosting, adding a carrier or a shipment from the page, undoing a load. The last one is in the runbook step.

## Done when

All tests and CI pass, and someone who has never seen it can start it from the README, load a file, fix an invoice and confirm a new layout without help.

## What changed while building

A fresh agent was told to break it, and found ways past a person that the tests above had missed. That led to these additions:

- **A new reason, `bank_unread`.** When the columns of a row have moved, its bank details cannot be read. Someone has to look for them, or say that there are none.
- **The bank warning belongs to the file, not to the box.** It stays when someone types other details over the ones that came in.
- **A tick belongs to a value.** Editing the value takes the tick back.
- **A layout without bank details needs a clear yes**, and a new layout cannot replace one that the person did not see.
- **The same file sent again is a duplicate** of what it became the first time, even if that was corrected.
- **A shipment is looked up in the invoices**, so one that was accepted as unknown is still found when it is billed again. Being another carrier's shipment no longer hides the other reasons. The labels of two test documents gained `price_differs` because of this.
- **When the answer to a load gets lost**, the page looks at the document before it says what happened.

Not checked yet: someone new starting it from the README alone, and a screen reader.
