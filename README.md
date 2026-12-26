# Invoice intake

Northgate Freight is a made-up logistics company. Its carriers send invoices as CSV files, and every carrier lays them out differently. Someone has to retype them and spot the mistakes.

I built this to load the correct invoices into Postgres without retyping. Everything else stops, with a plain reason, for a person to look at.

This is the first part. It reads CSV files from the command line and uses no AI. PDFs, emails and a web page come later. The full plan is in [the design](docs/design.md).

## What happens to a file

1. The original is kept exactly as it came.
2. The carrier's saved column map says which column is which, and how that carrier writes dates and amounts.
3. Code checks the sums, the date, the shipment, the agreed price, the bank details and whether we have seen it before.
4. Each invoice gets one of four outcomes.

| Outcome | Meaning |
|---|---|
| Loaded | Every check passed |
| Needs a person | Something has to be decided or corrected |
| Duplicate | We already have it |
| Rejected | Empty, damaged or not a CSV |

A stopped invoice shows every reason, not only the first. For example: "The lines add up to 410.00, but the subtotal says 401.00."

## Run it

You need [uv](https://docs.astral.sh/uv/) and a running Postgres, version 16 or later. On a Mac, [Postgres.app](https://postgresapp.com) is enough: open it and press Start.

```bash
uv sync
```

```bash
uv run invoice-intake setup-demo
```

This creates a database called `invoice_intake` with made-up carriers and shipments. Then load a file. Each carrier's id is in `evaluation/data/reference.json`, and `evaluation/data/labels.json` says which file came from which carrier.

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

Both empty their own database first. They refuse to touch any other.

The score, run on 26 December 2026. I set the targets before building it.

| | Target | 45 generated | 11 written by hand |
|---|---|---|---|
| Wrongly loaded | 0 | 0 | 0 |
| Duplicates caught | All | 2 of 2 | None planted |
| Clean ones loaded without help | 80% | 25 of 25 | 7 of 7 |
| Stopped for exactly the right reasons | 90% | 18 of 18 | 4 of 4 |

**What this does not show.** A perfect score here says little about real invoices. The documents are invented, and they were written from the same rules as the checks. It shows that the parts do what the design says. Real files will be messier, and with so few documents a small error rate could easily go unseen.

On the first run, two stopped documents were marked wrong. The mistake was in the scoring: it counted one reason on several lines as several different reasons. I fixed the scoring and did not change any label.

The score did not find the worst mistakes. A separate review, done by an AI agent told to break the loader, did. It got wrong invoices to load, and a pair of stray quote marks made two invoices vanish without a word, all while the score was perfect. Each of those is now a test.

**Known limits**

- Tax only has to be believable: the same sign as the subtotal and not larger than it. The rate itself is not checked.
- Two numbers such as `1-12` and `11-2` count as the same number, because dashes are ignored. If they arrive in one file they stop together, and the reason can be confusing.
- A cell with a line break in it stops the whole file, even when the carrier meant it.

## How it stays safe

- **A crash leaves nothing half done.** Each file is one database transaction.
- **Two uploads at once cannot load an invoice twice.** Files from one carrier take turns, and Postgres refuses a second active invoice with the same number.
- **Amounts are exact.** They are decimals all the way through, never floating point.
- **Unclear values are refused, not guessed.** `03/04/2026` stops unless we know how that carrier writes dates. A file with a stray quote mark is refused whole, because it can hide the invoices after it.
- **Bank details never appear in a reason or on the command line.**

## Where the code is

| File | Job |
|---|---|
| `values.py` | Text to amounts and dates |
| `csv_reader.py` | A carrier's CSV to invoices |
| `checks.py` | All the checks |
| `decide.py` | Duplicates and the outcome |
| `store.py` | Everything that talks to Postgres |
| `intake.py` | Joins the parts for one file |
| `evaluation/` | Test documents, their right answers and the score |

## Not here yet

- PDF and email invoices, and the model that will read unfamiliar ones
- The screens where a person accepts, corrects or replaces an invoice
- Sign-in and hosting
