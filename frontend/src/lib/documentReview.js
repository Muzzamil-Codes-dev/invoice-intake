/** The decisions behind the "One document" page, as plain functions. */
import { INVOICE_FIELDS, fieldLabel, formatDate, formatMoney } from "../words.js";

const isAmount = (field) => /^(subtotal|tax|total|line \d+ amount)$/.test(field);

/** The kind of input a field gets: "date", "amount" or "text". */
export function inputKind(field) {
  if (field === "issued_on") return "date";
  return isAmount(field) ? "amount" : "text";
}

export const lineFields = (n) => [`line ${n} shipment`, `line ${n} description`, `line ${n} amount`];

/** Every field of an invoice: its own first, then those of each line. */
export const allFields = (lineCount) => [
  ...INVOICE_FIELDS,
  ...Array.from({ length: lineCount }, (_, index) => lineFields(index + 1)).flat(),
];

/** A value for reading, not for typing. */
export function showValue(field, value) {
  if (value === null || value === undefined || value === "") return "Nothing";
  if (field === "issued_on") return formatDate(value);
  return isAmount(field) ? formatMoney(value) : value;
}

/** An outcome of "needs_person" stays on a file that was read again, but nobody has to decide it. */
export const wasReadAgain = ({ decisions }) => decisions.some(({ action }) => action === "read_again");
export const isDecided = (document) => document.outcome !== "needs_person" || wasReadAgain(document);

/** Only the typed fields that differ from what was read. An emptied field counts. */
export const correctionsFrom = (read, typed) =>
  Object.fromEntries(Object.entries(typed).filter(([field, text]) => text.trim() !== (read[field] ?? "").trim()));

/** The message is part of the key, so accepting one price can never cover another. */
export const reasonKey = ({ code, field, message }) => JSON.stringify([code, field, message]);

/** The ticks that still stand after a new check. */
export function keepTicks(ticks, reasons) {
  const present = new Set(reasons.map(reasonKey));
  return new Set([...ticks].filter((key) => present.has(key)));
}

/** Changing a value takes back what was accepted about it, such as "I checked these bank details". */
export const dropTicksOf = (ticks, field) => new Set([...ticks].filter((key) => JSON.parse(key)[1] !== field));

/** Reasons that go under a field, by field, and those that belong to the whole document. */
export function splitReasons(reasons, values) {
  const byField = {};
  const wholeDocument = [];
  for (const reason of reasons) {
    if (reason.field && reason.field in values) (byField[reason.field] ??= []).push(reason);
    else wholeDocument.push(reason);
  }
  return { byField, wholeDocument };
}

/** The ids that let "Fix the total" jump to the right control. */
export const fieldId = (field) => `field-${field.replaceAll(" ", "-")}`;
export const tickId = ({ code, field }) => `tick-${code}-${field ?? "whole"}`.replaceAll(" ", "-");
export const NOTE_ID = "review-note";
export const SUMMARY_ID = "review-summary";

/** "total" becomes "the total", and "line 2 amount" stays as it is. */
export function inSentence(field) {
  const label = fieldLabel(field).toLowerCase();
  return field.startsWith("line ") ? label : `the ${label}`;
}

function howToFix({ code, field }) {
  if (field === "lines" && code === "missing_field") return "It has no lines, so it can only be rejected";
  if (field === "lines" || code === "not_read") return "It can only be rejected";
  if (field === "columns") return "Fill in the values from the original";
  if (!field) return "Look at the message at the top";
  return `${code === "missing_field" ? "Fill in" : "Fix"} ${inSentence(field)}`;
}

/** What a person has to do before this can be loaded: `[{text, target}]`, `target` being an id. */
export function whatIsNeeded({ reasons, ticks, note }) {
  const needs = new Map();
  for (const reason of reasons.filter(({ may_accept }) => !may_accept)) {
    const isInput = reason.field && reason.field !== "lines" && reason.field !== "columns";
    const target = isInput ? fieldId(reason.field) : SUMMARY_ID;
    if (!needs.has(reason.field)) needs.set(reason.field, { text: howToFix(reason), target });
  }
  const toAccept = reasons.filter(({ may_accept }) => may_accept);
  const unticked = toAccept.find((reason) => !ticks.has(reasonKey(reason)));
  const list = [...needs.values()];
  if (unticked) list.push({ text: "Tick what you accept", target: tickId(unticked) });
  if (toAccept.length && !note.trim()) list.push({ text: "Add a note", target: NOTE_ID });
  return list;
}

/** The fields in which two invoices differ, as people would read them. */
export function compareInvoices(first, second) {
  const fields = [...new Set([...Object.keys(first), ...Object.keys(second)])];
  return fields
    .map((field) => ({
      field,
      first: showValue(field, first[field]),
      second: showValue(field, second[field]),
    }))
    .filter((row) => row.first !== row.second);
}

/** The document to do after this one, starting over at the oldest. Null when none is left. */
export function nextWaiting(documents, id) {
  const others = documents.filter((document) => document.id !== id);
  return others.find((document) => document.id > id) ?? others[0] ?? null;
}
