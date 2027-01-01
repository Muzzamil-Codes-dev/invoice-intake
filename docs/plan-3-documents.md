# Invoice intake, plan 3: PDFs and emails, read by a model that is not trusted

> **For agentic workers:** use superpowers:executing-plans, task by task.

**Goal:** a PDF or an email becomes invoices that go through the same checks as a CSV. A model may say where a value is. Code decides whether to believe it.

**Architecture:** the text is taken out by code, a model points at each value with the words around it, and code looks those words up in the text before reading the value. The model's answer is saved with the file, because the app reads a file again each time someone opens it, and asking twice could give two answers.

**Tech:** pypdf for text, Python's own email parser, the OpenAI SDK behind a small interface. reportlab only to make test PDFs.

**Spec:** [design.md](design.md), "Reading", "How it is measured" and step 4 of "Order of work".

## Rules for every task

- The rules of plans 1 and 2 still hold. Test first.
- No paid calls in the app's tests, CI or demo. `recorded` is the default reader and needs no key.
- The model has no tools and never sees what we have on file. The document is passed as data.
- No model call inside a database transaction, and none for a carrier we do not know.
- Nothing is dropped silently. Every attachment and every failed call becomes a document with a reason.

## Decisions made here

1. **The model copies, code reads.** It returns each value as it is written, with the words around it. Code parses dates and amounts. So the model never turns 1.234,50 into a number.
2. **A value counts only as a whole.** 234.50 is not accepted out of 1,234.50, nor 100.00 out of -100.00.
3. **Code looks for bank details itself.** A model that overlooks a changed account would otherwise switch off the check against fraud. This covers the text of an email as well as what is attached.
4. **One new reason, `not_read`:** a scan, a locked file, no model, or not exactly one invoice. It waits for a person, who can only reject it.
5. **Known PDF layouts read by code are left out for now.** The design allows them. They save money, not mistakes, so they can wait until the model has been measured.
6. **The recorded answers are made from the answer key, not by a model.** They show that the parts work together and say nothing about how well a model reads. Only the paid run can.

## Files

| File | Job |
|---|---|
| `src/invoice_intake/document_text.py` | What kind of file it is, and the text of each PDF, email and attachment |
| `src/invoice_intake/reader.py` | The shape of an answer, and the two readers: recorded and OpenAI |
| `src/invoice_intake/quoted.py` | Turns an answer into a reading, believing only what is in the text |
| `src/invoice_intake/bank_lines.py` | Finds bank details without a model |
| `src/invoice_intake/intake.py`, `store.py`, `review.py` | Ask once, save the answer, read again from it |
| `migrations/007_documents.sql` | `files.kind`, `files.answers`, the sentence for `not_read` |
| `evaluation/documents.py` | Made-up PDFs and emails with known answers |
| `evaluation/wrong_answers.py` | The same documents, read by a model that is wrong on purpose |
| `evaluation/live.py` | The paid run, with a limit. Not run yet |

## Review focus

- An answer without lines skips every check today and would load. It has to stop.
- New bank details in the email, with a clean PDF attached.
- An attachment we cannot read, next to one we can.
- The model is down, or there is no key.
- A document that gives the model orders.

## Tasks

- [x] 1. Text out of PDFs and emails
- [x] 2. Believing an answer, and finding bank details
- [x] 3. Saving the answer, and loading through the same checks
- [x] 4. The two readers
- [x] 5. Made-up documents, their score, and a model that is wrong on purpose
- [x] 6. The page: PDFs and emails can be dropped, and a field points at its line
- [x] 7. The paid run, ready but not started
- [x] 8. README
