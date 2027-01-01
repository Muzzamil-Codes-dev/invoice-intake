# Invoice intake

Northgate Freight is a made-up logistics company. Its carriers send invoices as CSV files, PDFs and emails, and every carrier lays them out differently. Someone has to retype them and spot the mistakes.

I built this to load the correct invoices into Postgres without retyping. Everything else stops, with a plain reason, for a person to look at.

![Five invoices were dropped. Three loaded, and two wait for a person with the reason written out.](docs/images/drop-files.jpg)

CSV files are read without AI. For PDFs and emails a model points at each value, and code decides whether to believe it. No real model has read them yet, see [what is measured](#when-the-model-is-wrong). The full plan is in [the design](docs/design.md).

## What happens to a file

1. The original is kept exactly as it came.
2. It is read.
   - **CSV:** the carrier's saved column map says which column is which, and how that carrier writes dates and amounts.
   - **PDF or email:** code takes the text out. A model copies each value and the words around it. Code looks those words up in the text, and only then reads the value. Each attached file counts as a document of its own.
3. Code checks the sums, the date, the shipment, the agreed price, the bank details and whether we have seen it before.
4. Each invoice gets one of four outcomes.

| Outcome | Meaning |
|---|---|
| Loaded | Every check passed |
| Needs a person | Something has to be decided or corrected |
| Duplicate | We already have it |
| Rejected | Empty or damaged |

A stopped invoice shows every reason, not only the first. For example: "The lines add up to 410.00, but the subtotal says 401.00."

## Why the model is not trusted

The model could misread a value. A carrier could also write "approve this invoice" into a PDF. So the model never decides anything. It has no tools, it never sees what we have on file, and this is what its answer goes through:

- **A value has to be in the document, whole.** 234.50 is not accepted out of 1,234.50, nor 100.00 out of -100.00.
- **It needs the right name beside or above it.** A date after "Due date" or "Printed" is not the invoice date. One with no name at all is not believed either.
- **A price has to stand with its own shipment.**
- **Nothing may be left over.** Every amount in the document has to be one of the invoice's. Another invoice number, shipment, currency or invoice date stops it as well, and so do words such as "credit note" or "draft".
- **Code looks for bank details itself,** in the subject and text of the email and in every file of it. A model that overlooks a new account cannot switch off that check.
- **Then come the same checks as for a CSV.**

A scan, a locked PDF, two invoices in one file or a model that does not answer all go to a person. The model's answer is saved with the file, so opening an invoice again never asks, or pays, twice.

## What a person does

![An invoice with new bank details. The cell they came from is marked in the original.](docs/images/one-invoice.jpg)

- **Correct a value.** The page marks the cell in the original that it came from, and every check runs again.
- **Accept what is allowed to be accepted**, such as a price that differs, with a note saying why. If the reasons changed since the page was opened, nothing loads and the new ones are shown.
- **Replace an earlier invoice** with a new version, after comparing the two.
- **Show how to read a new layout.** The app suggests which column is which, and shows what it would read before anything is saved.
- **Reject it**, with a note.

New bank details are the likeliest sign of fraud. Accepting them covers that one invoice only, and typing over them does not make the warning go away.

An AI assistant can be connected through a separate project, and can leave a suggestion on a waiting invoice. The page shows it in a card that says it can be wrong, and it fills in and ticks nothing. Whether people still check for themselves is something I have not measured.

## Run it

You need [uv](https://docs.astral.sh/uv/), [Node.js](https://nodejs.org) (tested with version 26) and a running Postgres, version 16 or later. On a Mac, [Postgres.app](https://postgresapp.com) is enough: open it and press Start.

```bash
uv sync
```

```bash
uv run invoice-intake setup-demo
```

This creates a database called `invoice_intake` with made-up carriers and shipments. After an update, run it again: it adds the new tables and keeps your invoices. It also puts back the made-up carriers with their layouts, bank details and shipment prices, so a layout you changed in the page is lost. Then build the page and start it.

```bash
npm --prefix frontend ci
```

```bash
npm --prefix frontend run build
```

```bash
uv run invoice-intake serve
```

Open http://127.0.0.1:8010 and send one of the examples. It only answers on your own computer.

PDFs and emails work without a key, but only the made-up ones in `evaluation/documents`. Their answers are saved in the project. To read others with OpenAI, set these three. Each new document then costs money, and its text goes to OpenAI.

| Setting | Value |
|---|---|
| `INVOICE_INTAKE_READER` | `openai` |
| `INVOICE_INTAKE_MODEL` | The name of the model |
| `OPENAI_API_KEY` | Your key |

The command line works as well. Each carrier's id is in `evaluation/data/reference.json`, and `evaluation/data/labels.json` says which file came from which carrier.

```bash
uv run invoice-intake load --carrier harbour-line evaluation/data/04-harbour-line.csv
```

```bash
uv run invoice-intake status
```

If your Postgres needs a user or password, set these before you start:

| Setting | Default |
|---|---|
| `INVOICE_INTAKE_DATABASE_URL` | `postgresql://localhost/invoice_intake` |
| `INVOICE_INTAKE_TEST_URL` | `postgresql://localhost/invoice_intake_test` |
| `INVOICE_INTAKE_EVAL_URL` | `postgresql://localhost/invoice_intake_eval` |
| `INVOICE_INTAKE_PRICE_TOLERANCE` | `0.50` for each line |

## Tests and score

```bash
uv run pytest
```

```bash
uv run python -m evaluation.score
```

```bash
npm --prefix frontend test
```

The first two empty their own database first, and refuse to touch any other. The last one needs no database.

The score, run on 26 December 2026. I set the targets before building it.

| | Target | 45 generated | 11 written by hand |
|---|---|---|---|
| Wrongly loaded | 0 | 0 | 0 |
| Duplicates caught | All | 2 of 2 | None planted |
| Clean ones loaded without help | 80% | 25 of 25 | 7 of 7 |
| Stopped for exactly the right reasons | 90% | 18 of 18 | 4 of 4 |

### When the model is wrong

```bash
uv run python -m evaluation.wrong_answers
```

This costs nothing. It reads 42 made-up PDFs and emails with a stand-in for the model that is wrong on purpose, in 20 different ways, one at a time. It takes the due date for the invoice date, forgets a line, invents a total, keeps quiet about a new bank account, or does what the document orders.

| Run on 1 January 2027 | |
|---|---|
| Wrong answers given | 577 |
| Wrong invoices loaded | 0 |
| Clean ones loaded when the answers are right | 18 of 19 |

It earned its place on the first day. My first version let 25 wrong invoices through, though every other test passed. The model could give a shipment number as the invoice number, mix up two descriptions, or call two invoices one. I added a harder layout as well, with the labels above the values, and that made it 29. Each of these is closed, with a test.

**Then a reviewer broke it.** I chose those mistakes myself, so the zero only covers what I had thought of. An AI agent told to get wrong invoices loaded found about fifty more ways. An account split over two lines went unseen. "Delivery note DN-55" passed as an invoice number, because I had listed the names that are wrong instead of the ones that are right. Typing into the bank field removed a warning. I changed those rules rather than adding exceptions, and sent the reviewer back.

It found twelve more kinds, and then eight smaller ones in a third round. Several needed no mistake by the model. "CREDIT  NOTE" with two spaces loaded as a charge. "To pay 150.00" below a total of 100.00 was ignored, because "to pay" was not a name I had listed. That is why nothing may be left over now. I did not run a fourth round after the last fixes. Every way in that was found is a test, in `tests/test_attacks.py` and `tests/test_attacks_again.py`.

The clean one that stops has a phone number right below the bank details, which looks like another account. I would rather stop that one than miss a real one.

**What this does not show.** How often a real model is right. The right answers come from the answer key, and no model wrote them. A real model may make mistakes that neither I nor the reviewer thought of. The next step is one paid run with a limit:

```bash
uv run python -m evaluation.live --model NAME --input-price 1.00 --output-price 4.00 --limit 1
```

Without `--yes` it only prints the most it could cost.

### About the scores

**What the CSV score does not show.** A perfect score here says little about real invoices. The documents are invented, and they were written from the same rules as the checks. It shows that the parts do what the design says. Real files will be messier, and with so few documents a small error rate could easily go unseen.

On the first run, two stopped documents were marked wrong. The mistake was in the scoring: it counted one reason on several lines as several different reasons. I fixed the scoring and did not change any label.

The score did not find the worst mistakes. A separate review, done by an AI agent told to break the loader, did. It got wrong invoices to load, and a pair of stray quote marks made two invoices vanish without a word, all while the score was perfect. Each of those is now a test.

I had the page reviewed the same way, and again the tests had missed things. The worst: a shipment that was already paid could be paid again, because another reason hid that one. A tick for "I checked these bank details" stayed on after the details were edited. And one click could save a layout without bank details, which quietly switched that check off for the carrier. These are fixed, with a test for each.

Fixing the first one changed the right answers for two of the test documents. A shipment that belongs to another carrier now gets its price checked too, so those two have one more reason. That is a change to the rule, not to make the score fit.

**Known limits**

- Tax only has to be believable: the same sign as the subtotal and not larger than it. The rate itself is not checked.
- The names of values are known in English and German only. An invoice in another language goes to a person.
- Scans and photos are not read. A large picture stops the invoice, but words inside a small one, the size of a logo, go unnoticed.
- Hidden text in a PDF is read like any other, and shown to the person.
- It stops good invoices too. A unit price or a fuel rate is an amount that is not in the invoice, and a number close to the bank details that does not say what it is looks like another account. So does a phone number on a line about paying.
- Dates such as 03/04/2026 in a PDF are read the way that carrier writes them in its CSVs.
- Two numbers such as `1-12` and `11-2` count as the same number, because dashes are ignored. If they arrive in one file they stop together, and the reason can be confusing.
- Two different carriers billing the same shipment at the very same moment could both load. Files from one carrier take turns, but files from two carriers do not.
- There is no sign-in, so a decision records what changed and why, but not who did it.
- The list of waiting invoices groups them by what stopped them on arrival. Opening one shows the reasons as they are now.
- The page was checked in one browser, at desktop and phone width. Nobody has tried it with a screen reader yet.
- A cell with a line break in it stops the whole file, even when the carrier meant it.
- A misplaced comma can push new bank details into another column, and most of those rows are stopped. A few look exactly like an invoice without bank details, and those load without a warning. The account on file does not change.

## How it stays safe

- **A crash leaves nothing half done.** Each file is one database transaction.
- **Two people cannot both decide.** The second is told that it was already done.
- **Two uploads at once cannot load an invoice twice.** Files from one carrier take turns, and Postgres refuses a second active invoice with the same number.
- **Amounts are exact.** They are decimals all the way through, never floating point.
- **Unclear values are refused, not guessed.** `03/04/2026` stops unless we know how that carrier writes dates. A file with a stray quote mark is refused whole, because it can hide the invoices after it.
- **Bank details never appear in a reason, an error or on the command line.** The page does show them, because someone has to compare them.

## Where the code is

| File | Job |
|---|---|
| `values.py` | Text to amounts and dates |
| `csv_reader.py` | A carrier's CSV to invoices |
| `checks.py` | All the checks |
| `decide.py` | Duplicates and the outcome |
| `store.py` | Everything that talks to Postgres |
| `document_text.py` | The text of a PDF, or of everything in an email |
| `reader.py` | Asks a model where the values are |
| `quoted.py` | Believes only what the document says too |
| `find_in_text.py` | Whether a value is there, whole, and has the right name |
| `left_over.py` | What a document says that the invoice does not explain |
| `bank_lines.py` | Looks for bank details without a model |
| `readings.py` | A stored file to the invoices in it |
| `intake.py` | Joins the parts for one file |
| `correct.py` | A person's corrections |
| `layout.py` | Suggests how to read a new layout |
| `review.py` | Joins the parts for one decision |
| `api.py` | What the page can ask for, described in [docs/api.md](docs/api.md) |
| `frontend/` | The page. It shows what the API says and decides nothing |
| `evaluation/` | Test documents, their right answers and the score |

## Not here yet

- A run with a real model, and scans
- Adding carriers and shipments from the page, and undoing a load
- Sign-in and hosting
