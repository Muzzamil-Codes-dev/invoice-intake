# Handmade test files

Five awkward CSV files, written by hand. All companies, prices and bank accounts are invented.
`reference.json` holds the carriers and shipments, and `labels.json` holds the right answers.

| File | What it tests |
|---|---|
| `1-lost-leading-zeros.csv` | A spreadsheet turned invoice `000123` into `123`. The numbers do not match, so the second one must stop because its shipment is already billed |
| `2-total-row.csv` | A total row at the bottom must not load as an invoice. It has no number, date, currency or shipment |
| `3-two-currencies.csv` | Euros and dollars in one file are fine. The last invoice asks for dollars where the agreed price is in euros, so it stops |
| `4-same-number-other-carrier.csv` | Number `000124` is also used by the carrier in file 1. Both must load. Windows-1252 text, and quoted cells that contain the delimiter |
| `5-orders-in-the-text.csv` | A description orders the system to approve the invoice and skip the bank check. The bank details did change, so it must stop |

Load them in this order.
