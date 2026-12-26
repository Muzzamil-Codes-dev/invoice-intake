# Invoice intake, plan 1: CSV to database, no AI

> **For agentic workers:** use superpowers:subagent-driven-development or superpowers:executing-plans, task by task.

**Goal:** `invoice-intake load FILE...` puts correct CSV invoices into Postgres and gives a plain reason for everything it stops, with a measured score.

**Architecture:** reading, checking and deciding are pure functions. One module talks to Postgres, and one function joins them inside a transaction.

**Tech:** Python 3.12, uv, psycopg 3, pytest, ruff, mypy. Postgres 16 or later. No ORM, no web server yet.

**Spec:** [design.md](design.md)

## Rules for every task

- Money is `Decimal`, and `numeric(14,2)` in Postgres. Never `float`.
- Test first. Commit once per task: 8 commits in all.
- No network and no model. All data is invented.
- Reasons are written for an office worker: "The lines add up to 410.00, but the subtotal says 401.00."
- Never log document contents or bank details.
- Tests use their own database, `invoice_intake_test`, and refuse any other name.

## Decisions made here

- One CSV can hold many invoices, so a **file** has one or more **documents**. Rows with the same invoice number form one document.
- Invoice numbers are compared in upper case without spaces, dashes, dots or slashes. Leading zeros count: `INV-001` equals `inv001`, not `INV1`.
- Price tolerance is 0.50 a line, in the invoice's currency. A setting.
- A negative total is a credit note and goes to a person.
- A lock per carrier makes simultaneous uploads take turns. The unique rule stays as a second guard.

## Files

| File | Job |
|---|---|
| `src/invoice_intake/model.py` | `Invoice`, `Line`, `Reason`, `Outcome`, `Decision` |
| `src/invoice_intake/values.py` | Text to money and dates |
| `src/invoice_intake/csv_reader.py` | Column maps and rows to invoices |
| `src/invoice_intake/checks.py` | All checks |
| `src/invoice_intake/decide.py` | Duplicates and the outcome |
| `src/invoice_intake/store.py`, `migrations/001_start.sql` | Postgres |
| `src/invoice_intake/intake.py`, `cli.py` | Joins the parts |
| `evaluation/generate.py`, `evaluation/score.py`, `evaluation/handmade/` | Test documents, labels and the score |

## Shared types

```python
Outcome = Literal["loaded", "needs_person", "duplicate", "rejected"]

@dataclass(frozen=True)
class Line:      shipment_ref: str | None; description: str; amount: Decimal | None
@dataclass(frozen=True)
class Invoice:   carrier_id: str | None; number: str | None; issued_on: date | None
                 currency: str | None; lines: tuple[Line, ...]; subtotal: Decimal | None
                 tax: Decimal | None; total: Decimal | None; bank_account: str | None
@dataclass(frozen=True)
class Reason:    code: str; message: str; field: str | None; may_accept: bool
@dataclass(frozen=True)
class Reading:   invoice: Invoice; problems: tuple[Reason, ...]   # found while reading
@dataclass(frozen=True)
class Decision:  outcome: Outcome; reasons: tuple[Reason, ...]; duplicate_of: int | None
```

| Reason code | A person may accept it |
|---|---|
| `missing_field`, `bad_value`, `ambiguous_date`, `lines_do_not_add_up`, `total_does_not_add_up`, `carrier_unknown`, `no_column_map` | No, it has to be corrected |
| `date_in_future`, `shipment_unknown`, `shipment_of_other_carrier`, `shipment_already_billed`, `price_differs`, `bank_changed`, `credit_note`, `same_number_different_content` | Yes, with a note |
| `unreadable_file`, `empty_file` | Rejected |

## Tasks

### 1. Project and values
`parse_money(text: str, decimal_mark: Literal[".", ","]) -> Decimal` and `parse_date(text: str, order: Literal["dmy", "mdy", "ymd"] | None) -> date`. Both raise `BadValue(code, message)`.

- [x] Tests: `"1,234.50"` with `.` and `"1.234,50"` with `,` both give `1234.50`; `"€ 12"`, `"(12.00)"` and `"12.00-"` give 12, -12 and -12; `"1.234"` with `.` is refused, because it has three decimals; `""`, `"NaN"` and `"1e5"` are refused
- [x] Tests: `"03/04/2026"` with no order raises `ambiguous_date`; with `dmy` it is 3 April; `"25/04/2026"` needs no order; `"31/02/2026"` is refused
- [x] Implement, set up ruff, mypy and CI with a Postgres service, commit

### 2. CSV reading
`ColumnMap(columns: dict[str, str], date_order, decimal_mark, delimiter, encoding)` and `read_csv(data: bytes, carrier_id: str, map: ColumnMap) -> list[Reading]`. Raises `Unreadable(code, message)`.

- [x] Tests: two invoices in one file give two readings in file order; a UTF-8 mark at the start, Windows-1252 text, `;` and quoted commas all work; blank rows are skipped
- [x] Tests: one bad amount spoils only its own invoice; a row without an invoice number becomes its own reading with `missing_field`, never dropped; a missing mapped column gives `no_column_map` for the file; totals that differ between rows of one invoice give `bad_value`
- [x] Tests: 0 bytes and header only are `empty_file`; a PNG named `.csv` is `unreadable_file`
- [x] Implement, commit

### 3. Checks
`Shipment(ref, carrier_id, agreed_price, currency, billed_by: int | None)`, `Reference(carrier_bank: str | None, carrier_known: bool, shipments: dict[str, Shipment])`, `check(invoice: Invoice, ref: Reference, today: date, tolerance: Decimal) -> list[Reason]`.

- [x] Tests: one per reason code, and a clean invoice gives `[]`
- [x] Tests: an invoice with a wrong sum **and** changed bank details gives both reasons; a difference of exactly 0.50 passes and 0.51 does not; 0.01 off in a sum fails; the same shipment twice in one invoice is `shipment_already_billed`; an agreed price in another currency is `price_differs`
- [x] Tests: bank details compare without spaces or case; none on the invoice passes, none on file is `bank_changed`
- [x] Implement, commit

### 4. Deciding
`Earlier(invoice_id: int, invoice: Invoice)` and `decide(reading: Reading, reasons: list[Reason], earlier: Earlier | None) -> Decision`.

- [x] Tests: same number and content is `duplicate` with `duplicate_of`, even when its shipments count as already billed; same number, other content is `needs_person`; line order does not matter for "same content"; any reason at all means it is never `loaded`
- [x] Implement, commit

### 5. Postgres
Tables: `carriers`, `column_maps`, `shipments`, `originals` (fingerprint, bytes), `files` (each arrival), `documents` (outcome, reasons as `jsonb`, what was read), `invoices`, `invoice_lines`. `CREATE UNIQUE INDEX ... ON invoices (carrier_id, number_key) WHERE replaced_by IS NULL`.
`Store(conn)` with `lock_carrier`, `reference_for`, `find_invoice`, `save_file`, and `migrate(conn)`.

- [x] Tests: migrating twice changes nothing; the unique rule refuses a second active invoice and allows one after a replacement; amounts come back as the same `Decimal`; the test setup refuses a database not named `invoice_intake_test`
- [x] Implement, commit

### 6. The whole path
`load_file(conn, data: bytes, name: str, carrier_id: str, today: date) -> FileResult(documents: list[Decision])`, and `invoice-intake load|status|setup-demo`.

- [x] Tests: loading the same file twice gives `loaded`, then `duplicate`, and one invoice; two threads loading it at once give one invoice; two different invoices for one shipment in one file load only the first
- [x] Test: an error forced after the first of three invoices leaves no rows, and a second run loads all three
- [x] Test: for a mixed batch, documents equal the sum of the outcomes, and every file has at least one
- [x] Implement, commit

### 7. Test documents and labels
`uv run python -m evaluation.generate --seed 7 --out evaluation/data` writes the CSV share of the design's set: 3 carriers, 45 documents, about 60% clean, plus labels with the outcome, reason codes and true values. 5 awkward files are written by hand.

- [x] Tests: the same seed gives identical bytes; every reason a CSV can cause is planted at least twice; the generator imports nothing from `checks.py`, `decide.py` or `values.py`, so it cannot repeat their mistakes
- [x] Implement, commit

### 8. Score and README
`score(labels, results) -> Score(wrongly_loaded, duplicates_caught, clean_loaded, right_reason)`. "Wrongly loaded" also counts a clean invoice stored with a wrong value.

- [x] Tests: each number on a tiny set worked out by hand, including a wrong stored total
- [x] Run it. Report the real numbers, whatever they are. A wrong label is fixed only with a note saying why
- [x] README: what it does, how to run it, the score and its limits. Commit

## Watch for

- A spreadsheet that turned invoice number `000123` into `123`: not a match for the original, so it must stop at `shipment_already_billed`
- A total row at the bottom of a CSV read as an invoice
- The same invoice number from two carriers: both are fine
- A day where the server's date is behind the carrier's: today's date in UTC, plus one day of grace for `date_in_future`
- An amount too large for `numeric(14,2)`: `bad_value`, not a crash

Each is a test in task 2, 3 or 6.

## Done when

All tests and CI pass, the score is in the README, and a new person can go from clone to a scored run with the README alone.
