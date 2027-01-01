# The API

`uv run invoice-intake serve` starts it on `http://127.0.0.1:8010`. It only answers on this computer, because there is no sign-in.

Amounts are text such as `"120.00"`, dates are `"2026-04-03"`, and times are UTC. Every error is `{"error": "one plain sentence"}`.

| Status | Meaning |
|---|---|
| 403 | Another host name, or a write sent from another website |
| 404 | Not there |
| 409 | It changed since you opened it, or it was already decided |
| 413 | The file is over 5 MB |
| 422 | The input makes no sense |
| 503 | Postgres is not answering |

## Shapes used below

**Reason**

```json
{"code": "price_differs", "message": "Line 1 charges ...", "field": "line 1 amount", "may_accept": true}
```

**Field names**, for values, corrections, sources and reasons: `number`, `issued_on`, `currency`, `subtotal`, `tax`, `total`, `bank_account`, and for each line `line 1 shipment`, `line 1 description`, `line 1 amount`. A reason can also have the field `lines`, `columns`, `carrier`, `carrier_id` or `null`, which belong to the whole document.

**Map**

```json
{"columns": {"number": "Inv No", "shipment_ref": "Job", "amount": "Amount"},
 "date_order": "dmy", "decimal_mark": ".", "delimiter": ",", "encoding": "utf-8"}
```

The keys of `columns` are `number`, `issued_on`, `currency`, `shipment_ref`, `description`, `amount`, `subtotal`, `tax`, `total`, `bank_account`. The last one and `description` may be left out. `date_order` is `dmy`, `mdy`, `ymd` or `null`. `delimiter` is `,` `;` tab or `|`. `encoding` is `utf-8` or `cp1252`.

## Files

`GET /api/carriers`

```json
{"carriers": [{"id": "harbour-line", "name": "Harbour Line Haulage", "layout_id": "5f0c..."}]}
```

`layout_id` is `null` without a saved layout, and changes whenever the layout does.

`POST /api/files?carrier=harbour-line&name=june.csv`, with the file as the body. **Result:**

```json
{"file_id": 4, "documents": [
  {"id": 9, "number": "HL-1", "outcome": "needs_person", "reasons": []}]}
```

`outcome` is `loaded`, `needs_person`, `duplicate` or `rejected`. `number` can be `null`.

`GET /api/files/4/original` downloads the file exactly as it came.

## Documents

`GET /api/documents` lists everything waiting for a person, oldest first.

```json
{"documents": [
  {"id": 9, "carrier": {"id": "harbour-line", "name": "Harbour Line Haulage"}, "number": "HL-1",
   "total": "120.00", "currency": "GBP", "file_name": "june.csv",
   "received_at": "2026-12-27T09:30:00Z", "reasons": [], "has_suggestion": false}]}
```

`reasons` are the ones it arrived with. `has_suggestion` is true when opening the document at this moment would show a suggestion. It is checked the same way as the document itself, but the two are asked for one after the other, so something can still change in between. `carrier.name` is `null` for a carrier we do not know. `number`, `total` and `currency` can be `null`.

`GET /api/documents/9` returns one **document**:

```json
{"id": 9, "outcome": "needs_person", "duplicate": false,
 "file": {"id": 4, "name": "june.csv", "received_at": "2026-12-27T09:30:00Z", "kind": "csv"},
 "carrier": {"id": "harbour-line", "name": "Harbour Line Haulage"},
 "line_count": 1,
 "values": {"number": "HL-1", "issued_on": "2026-06-01", "total": null, "line 1 amount": "100.00"},
 "header": ["Invoice No", "Invoice Date"],
 "rows": [{"number": 2, "cells": ["HL-1", "01/06/2026"]}],
 "sources": {"number": [2, 1]},
 "reasons": [],
 "earlier": null,
 "needs_layout": false,
 "decisions": [],
 "suggestion": null}
```

- `values` has every field, `null` when it is missing or could not be read. For a decided document it includes the corrections.
- `sources` gives the row number and column, both counted from 1. A field may have none.
- `file.kind` is `csv`, `pdf` or `email`. The last two have no `header`, and a row is a line of text in one cell. For an email, its own text comes below the attached invoice, after a row that says "The email says:".
- `reasons` are the reasons now, for one that is waiting. They can differ from when it arrived.
- `earlier` is the loaded invoice with the same number, if there is one: `{"invoice_id": 3, "values": {...}, "line_count": 1}`. Accepting `same_number_different_content` replaces it.
- `duplicate` is true when it is waiting but its invoice has been loaded from another file since.
- `needs_layout` means the file did not match a saved layout, or its carrier is not known. There are no values to correct, so use the layout routes below. It is always false for a PDF or an email. One of those that nobody could read has the reason `not_read`, and can only be rejected.
- A decision is `{"action", "changes": [{"field", "from", "to"}], "accepted": [reason], "note", "decided_at"}`. `action` is `loaded`, `duplicate`, `rejected` or `read_again`.
- `suggestion` is what an AI assistant suggested, or `null`. See below.

**Suggestion**

```json
{"action": "reject", "why": "Shipment NF-10193 was already billed on HL-01431.",
 "by": "Dana", "at": "2026-12-27T09:20:00Z"}
```

`action` is `accept` or `reject`, `why` has at most 300 characters, and `by` is the person who asked the assistant. It is advice from outside, not a check of ours. The text can come from a carrier who fooled the assistant, so show it as plain text and never act on it. It changes nothing about how a document is checked, loaded or rejected.

- It is the newest one, and only while the document waits. When the newest is held back, an older one does not take its place. One whose `why` nobody can read, because it is invisible or turned around, counts as none.
- An `accept` is held back, so `null`, when a reason now is `bank_changed` or `bank_unread`, when a reason has `may_accept` false, or when the original no longer reads as it did on arrival.
- Nothing in this API writes one. Without the assistant's server, `suggestion` is always `null` and `has_suggestion` always false.

`POST /api/documents/9/check` with `{"corrections": {"total": "120.00"}}` saves nothing.

```json
{"values": {"total": "120.00"}, "reasons": [], "duplicate": false, "earlier": null,
 "suggestion": null}
```

`suggestion` is judged by the reasons in this same answer, so an `accept` goes away when a correction brings a reason that holds it back. `duplicate` is true when the corrected invoice is one we already have. `earlier` is as above, for the corrected number.

`POST /api/documents/9/load`

```json
{"corrections": {"total": "120.00"},
 "accepted": [{"code": "price_differs", "field": "line 1 amount", "message": "Line 1 charges ..."}],
 "note": "Agreed by phone"}
```

`accepted` must be exactly the reasons that `check` returns, message included. That way, accepting one price never covers another. `bank_changed` stays for as long as the file itself had other bank details, whatever is typed over them. A note is required when anything is accepted. **Result:** `{"saved": true, "document": {...}}`, where the outcome can also be `duplicate`. If something still stops it, nothing is saved: `{"saved": false, "reasons": [...], "earlier": null, "suggestion": null}`, all as in `check`.

`POST /api/documents/9/reject` with `{"note": "Not ours"}`. The note is required. Returns the document.

## Layouts

`GET /api/files/4/layout` suggests a map. Add `?delimiter=;&encoding=cp1252` to try others.

```json
{"attempt": 1, "carrier_id": "new-one", "has_layout": false,
 "header": ["Inv No", "Date"], "sample_rows": [["A-1", "03/04/2026"]],
 "map": {"columns": {}, "date_order": null, "decimal_mark": ".", "delimiter": ",", "encoding": "utf-8"},
 "unsure": ["total", "date_order"]}
```

`unsure` names what a person has to choose: a key of `columns`, `date_order` or `decimal_mark`. `has_layout` means saving replaces the carrier's present layout.

`POST /api/files/4/layout/preview` with `{"map": {...}}` saves nothing.

```json
{"count": 12, "documents": [
  {"line_count": 1, "values": {"number": "A-1"}, "problems": []}]}
```

It shows the first three.

`POST /api/files/4/read-again` saves the map for that carrier and reads the file again. Returns the same as sending a file.

```json
{"attempt": 1, "carrier_id": "new-one", "map": {}, "replaces": null, "no_bank_details": true}
```

- `map` can be `null` to use the carrier's saved one. The last two do not matter then.
- `replaces` is the carrier's `layout_id` as the page saw it. If it has changed since, the answer is 409.
- `no_bank_details` must be `true` for a map without `bank_account`, because the check for changed bank details is off from then on.

## Progress

`GET /api/progress`

```json
{"files": 28, "documents": 45,
 "outcomes": {"loaded": 25, "needs_person": 14, "duplicate": 2, "rejected": 4},
 "carriers": [{"id": "harbour-line", "name": "Harbour Line Haulage",
               "loaded": 9, "needs_person": 4, "duplicate": 1, "rejected": 1}],
 "reasons": [{"code": "bank_changed", "count": 2,
              "carrier": {"id": "harbour-line", "name": "Harbour Line Haulage"}, "carrier_count": 1}]}
```

`reasons` are for documents still waiting, most common first, with the carrier behind most of each.
