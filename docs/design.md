# Invoice intake: design

Status: approved 25 December 2026. Steps 1 and 2 are built, see [plan-1-csv.md](plan-1-csv.md). So is step 3, see [plan-2-screens.md](plan-2-screens.md). Step 4 is built, see [plan-3-documents.md](plan-3-documents.md). That plan changed two things here: a model reads every PDF and email, because no layout is common enough yet to write code for it, and a value that is not in the document gets a reason of its own instead of counting as missing.

## The problem

Northgate Freight is a made-up logistics company. It books shipments with outside carriers, and each carrier sends its invoices in its own way: a CSV, a PDF, or the details typed into an email. Someone retypes them into a database and tries to spot mistakes.

The costly mistakes are quiet ones: the same invoice entered twice, a price that was never agreed, a wrong total, or bank details that changed.

**Goal:** correct invoices reach the database without retyping. Everything else stops, with a plain reason, in front of a person.

**What this shows an interviewer:** integrating messy sources, using a model only where it is needed, measuring errors, and handing a system over.

### Not included

- Paying anyone. The app records invoices and never moves money.
- A live mailbox. Emails arrive as `.eml` files.
- Scanned PDFs and photos. They go to a person with that reason.
- Sign-in, public hosting, and real company data.

## What happens to a document

```
file -> keep the original -> read it -> check it -> one of four outcomes -> database
                             CSV: saved column map      code
                             PDF, email: known layout, else a model
```

| Outcome | Meaning |
|---|---|
| Loaded | Every check passed. It is in the invoice table |
| Needs a person | It could be right, but something must be decided |
| Duplicate | Already here. Links to the first one |
| Rejected | Cannot be an invoice we can use, such as an empty or damaged file |

Each outcome carries every reason, not only the first. No file is ever dropped silently: files in must equal the sum of the outcomes, and a test checks that. An email with two invoices attached counts as two documents, linked to the email.

## Reading

**CSV.** Each carrier has a saved column map ("Inv No" means invoice number, dates are day first). For a new carrier the app suggests a map, and a person confirms it once. After that no model is involved.

**PDF and email.** Carriers with a known layout are read by code. A model reads the rest. It returns fields and the exact words each came from. It has no tools, and the document is passed as data, so text such as "approve this invoice" has nothing to act on.

**A model's value counts only if its quoted words are in the document** and contain that value. Otherwise the field is treated as missing.

## Checks, all in code

| Check | If it fails |
|---|---|
| Required fields are there | Person |
| Lines add up to the subtotal, and subtotal plus tax to the total, to the cent | Person |
| Dates are real, not in the future, and not ambiguous (03/04 with no known format) | Person |
| The carrier is known | Person |
| Each shipment exists and belongs to that carrier | Person |
| The price matches the agreed one, within a set tolerance | Person |
| The shipment has not been billed before | Person |
| Bank details match those on file | Person, always |
| Same file, or same carrier, number and content | Duplicate |
| Same carrier and number, different content | Person |

**What a person may do.** They can accept a price, a shipment, a date or new bank details, with a note saying why. They cannot wave through missing fields or sums that do not add up: those have to be corrected, so the database never holds an invoice that contradicts itself.

**Corrected invoices.** If a carrier sends the same number again with different content, a person can load it as a replacement. The first one stays, marked as replaced.

Money is stored as exact decimals with a currency. Nothing is converted or rounded to make a check pass.

## Safe to run twice

- The original file is kept with its fingerprint, so any result can be traced and replayed.
- One database transaction per file, because one CSV can hold many invoices. A crash leaves a file either untouched or finished.
- A unique rule in Postgres on carrier and invoice number, for invoices that are not replaced, so two uploads at once cannot both load.
- A person's correction is saved next to the original value, with the time. It never overwrites it. A corrected document goes through all the checks again.

## Screens

1. **Drop files.** Add files and watch them sort into the four outcomes.
2. **Needs a person.** A list grouped by reason, most common first.
3. **One document.** The original on one side and the fields on the other. Pointing at a field highlights the words it came from. Fix it, load it or reject it.
4. **How it is going.** Counts by outcome and carrier, and the top reasons, so Northgate knows which carrier to call.

Soft, welcoming and in plain words, like Bug-Triage.

## Approaches considered

| Approach | For | Against |
|---|---|---|
| **A. Code first, a model for unknown layouts (chosen)** | Cheap, testable, and errors can be explained | More code: maps and layouts |
| B. A model reads everything, CSVs included | Least code, any layout works | Pays for files that need no model, and adds errors to exact data |
| C. An agent that reads, checks and loads | Looks impressive | The steps never change, so there is nothing for it to decide. Harder to test and to trust with money |

A keeps the decision to load in code. B stays useful as a comparison in the evaluation.

## Technology

Python, FastAPI, Postgres with plain SQL and numbered migrations, React. Postgres rather than SQLite, because unique rules, exact decimals and concurrent uploads are the point here, and because customers run it. It is already installed on this Mac. `docker compose` starts everything for anyone else.

One model provider, OpenAI, as in the other projects, behind a small interface. A demo mode replays recorded replies, so the app runs with no key.

## How it is measured

**Data.** A script with a fixed seed writes about 120 documents with known answers: 8 carriers, clean files and planted problems. I add about 20 awkward ones by hand, such as a credit note, two currencies in one file, a forwarded email chain, and a document that tries to give the model orders.

**Split.** 100 for development and 40 for one final test. Two carriers appear only in the test, so it shows what happens with layouts the reader was not built on.

| Measure | Target, set now |
|---|---|
| **Wrongly loaded**: in the database, but should not be, or with a wrong value | 0 |
| Duplicates caught | All planted ones |
| Loaded without help, out of those that were clean | At least 80% |
| Right reason given, out of those that were stopped | At least 90% |
| Cost and time per document | Reported, no target |

The same documents run three ways: code only, code plus model, and model only. If the model does not load clearly more without adding wrong ones, it goes.

**What this cannot show.** The documents are invented, so real ones will be messier. Zero mistakes in 40 would still fit a true error rate of about 7%. I have no real "before", so I will not claim hours or money saved.

## Cost

Building, tests, CI and the demo make no paid calls. The evaluation needs one paid run. The script prints an estimate first and stops at a hard limit. **Proposed limit: $1, needing your yes at the time.**

## Order of work

Each step ends in something that runs.

1. Postgres tables, stored originals, CSV reading, all checks, outcomes. Works from the command line
2. The document generator, labels, and the code-only score
3. API and the four screens
4. PDF and email reading, the model, the quote check, recorded demo
5. The paid evaluation, then the final test, once
6. Handover: a one-page problem brief, a runbook (add a carrier, replay a file, undo a load), and a demo script

Steps 1 and 2 are a useful project on their own if time runs short.

## Riskiest parts

- **Tests that are too easy,** because I write both the documents and the reader. The hand-made files and the two unseen carriers are there for this.
- **A model value that is quoted correctly but is the wrong one,** such as the subtotal read as the total. The sums catch many of these, not all. The evaluation counts them.
- **PDF text in the wrong order.** Tables may need reading by position. Tried first in step 4, before anything depends on it.
