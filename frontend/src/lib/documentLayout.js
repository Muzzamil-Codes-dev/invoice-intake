/** The decisions behind confirming a new layout, as plain functions. */
import { LAYOUT_COLUMNS, OPTIONAL_COLUMNS } from "../words.js";
import { inSentence } from "./documentReview.js";

/** The name of the tick box for a file without bank details. */
export const NO_BANK = "no_bank_details";

export const layoutId = (name) => `layout-${name}`;

/** Column names someone can choose. Two with the same name cannot be told apart. */
export function usableColumns(header) {
  const plain = header.map((name) => name.trim().toLowerCase());
  return header.filter((_, index) => plain[index] && plain.filter((name) => name === plain[index]).length === 1);
}

/** The suggestion with a person's changes on top. What the server is unsure of starts empty. */
export function choicesFrom({ header, map, unsure }, changes = {}) {
  const suggested = (name, value) => (unsure.includes(name) ? "" : (value ?? ""));
  const names = usableColumns(header);
  const columns = {};
  for (const field of Object.keys(LAYOUT_COLUMNS)) {
    const guess = suggested(field, map.columns[field]);
    columns[field] = changes.columns?.[field] ?? (names.includes(guess) ? guess : "");
  }
  return {
    columns,
    date_order: changes.date_order ?? suggested("date_order", map.date_order),
    decimal_mark: changes.decimal_mark ?? suggested("decimal_mark", map.decimal_mark),
  };
}

/** The map to send. The delimiter and encoding are those the suggestion was made with. */
export const mapFrom = (choices, { delimiter, encoding }) => ({
  columns: Object.fromEntries(Object.entries(choices.columns).filter(([, name]) => name)),
  date_order: choices.date_order || null,
  decimal_mark: choices.decimal_mark,
  delimiter,
  encoding,
});

/** What is still open: `[{text, target}]`, `target` being the id of the control. */
export function whatLayoutNeeds({ carrierId, choices, hasNoBank = false }) {
  const needs = [];
  const need = (name, text) => needs.push({ text, target: layoutId(name) });
  if (!carrierId) need("carrier", "Choose the carrier");
  const used = new Set();
  for (const [field, name] of Object.entries(choices.columns)) {
    if (!name && !OPTIONAL_COLUMNS.includes(field)) need(field, `Choose ${inSentence(field)}`);
    if (name && used.has(name)) need(field, `\u201c${name}\u201d is chosen twice`);
    used.add(name);
  }
  if (!choices.date_order) need("date_order", "Choose the date order");
  if (!choices.decimal_mark) need("decimal_mark", "Choose the decimal mark");
  if (!choices.columns.bank_account && !hasNoBank) need(NO_BANK, "Confirm that it has no bank details");
  return needs;
}
