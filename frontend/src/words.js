/** Every word the page uses for what the server calls by a code or a field name. */

export const OUTCOMES = {
  loaded: { label: "Loaded", meaning: "Everything checked out. It is in the invoice records." },
  needs_person: { label: "Needs a person", meaning: "It could be right, but someone has to decide." },
  duplicate: { label: "Duplicate", meaning: "We already have this one, so nothing was added." },
  rejected: { label: "Rejected", meaning: "Not an invoice we can use." },
};

/** The order to show outcomes in: what needs attention comes first. */
export const OUTCOME_ORDER = ["needs_person", "loaded", "duplicate", "rejected"];

/**
 * `label` names the reason, `help` says what to do about it, and `accept` is the
 * wording for a tick box, only on reasons a person may accept.
 */
export const REASONS = {
  missing_field: {
    label: "Something is missing",
    help: "Fill it in from the original, or reject it and ask the carrier for a new one.",
  },
  bad_value: {
    label: "A value we cannot read",
    help: "Type what it should say.",
  },
  ambiguous_date: {
    label: "The date could mean two days",
    help: "Choose the right date.",
  },
  lines_do_not_add_up: {
    label: "The lines do not add up",
    help: "Correct the line or the subtotal that is wrong.",
  },
  total_does_not_add_up: {
    label: "The total does not add up",
    help: "Correct the subtotal, the tax or the total.",
  },
  carrier_unknown: {
    label: "We do not know this carrier",
    help: "A CSV can be given to the right carrier here. Anything else has to be rejected and sent again.",
  },
  no_column_map: {
    label: "The file has a new layout",
    help: "Show us which column is which. You only do this once.",
  },
  not_read: {
    label: "Nobody could read it",
    help: "Look at the original. If it is an invoice, reject this one and ask the carrier for a CSV or a PDF with text in it.",
  },
  also_says: {
    label: "It also says something else",
    help: "Look for it in the original. Reject this one if it changes what we should pay.",
    accept: "I looked, and this invoice is right",
  },
  date_in_future: {
    label: "The date is in the future",
    help: "Correct the date, or accept it if it is right.",
    accept: "This date is right",
  },
  shipment_unknown: {
    label: "We have no such shipment",
    help: "Correct the shipment number, or accept it if you know the job was done.",
    accept: "Accept this shipment",
  },
  shipment_of_other_carrier: {
    label: "The shipment belongs to another carrier",
    help: "Correct the shipment number, or accept it if this carrier did the job.",
    accept: "Accept this shipment from this carrier",
  },
  shipment_already_billed: {
    label: "The shipment was billed before",
    help: "Check that you are not paying twice before you accept it.",
    accept: "Accept billing this shipment again",
  },
  price_differs: {
    label: "The price is not the agreed one",
    help: "Correct the amount, or accept it if someone agreed to it.",
    accept: "Accept this price",
  },
  bank_changed: {
    label: "The bank details are different",
    help: "Call the carrier on a number you already have. Do not use one from the invoice.",
    accept: "I checked these bank details with the carrier",
  },
  bank_unread: {
    label: "The bank details could not be read",
    help: "Look for them in the original. If they are new, call the carrier on a number you already have.",
    accept: "I looked, and there are no bank details",
  },
  credit_note: {
    label: "This is a credit note",
    help: "Accept it if the carrier owes this money back.",
    accept: "Accept this credit note",
  },
  same_number_different_content: {
    label: "Same number as another invoice",
    help: "Compare the two. If you accept this one, it replaces the first.",
    accept: "Replace the first invoice with this one",
  },
  unreadable_file: {
    label: "The file cannot be read",
    help: "Ask the carrier to send it again.",
  },
  empty_file: {
    label: "The file is empty",
    help: "Ask the carrier to send it again.",
  },
};

const FIELDS = {
  number: "Invoice number",
  issued_on: "Invoice date",
  currency: "Currency",
  subtotal: "Subtotal",
  tax: "Tax",
  total: "Total",
  bank_account: "Bank details",
  lines: "Invoice lines",
  columns: "Columns",
  carrier: "Carrier",
  carrier_id: "Carrier",
};

const LINE_PARTS = { shipment: "shipment", description: "description", amount: "amount" };

/** The fields that belong to the invoice as a whole, in the order to show them. */
export const INVOICE_FIELDS = [
  "number",
  "issued_on",
  "currency",
  "subtotal",
  "tax",
  "total",
  "bank_account",
];

/** What a column in a layout can be, in the order to ask for them. */
export const LAYOUT_COLUMNS = {
  number: "Invoice number",
  issued_on: "Invoice date",
  currency: "Currency",
  shipment_ref: "Shipment number",
  description: "Description",
  amount: "Line amount",
  subtotal: "Subtotal",
  tax: "Tax",
  total: "Total",
  bank_account: "Bank details",
};
export const OPTIONAL_COLUMNS = ["description", "bank_account"];

export const DATE_ORDERS = {
  dmy: "Day first, such as 31/12/2026",
  mdy: "Month first, such as 12/31/2026",
  ymd: "Year first, such as 2026-12-31",
};
export const DECIMAL_MARKS = { ".": "A point, such as 1,234.50", ",": "A comma, such as 1.234,50" };
export const DELIMITERS = { ",": "Comma", ";": "Semicolon", "\t": "Tab", "|": "Upright bar" };
export const ENCODINGS = { "utf-8": "Usual (Unicode)", cp1252: "Older Windows files" };

/** What an assistant can suggest. A person still decides. */
export const SUGGESTIONS = { accept: "Accept this one", reject: "Reject this one" };

export const DECISIONS = {
  loaded: "Loaded",
  duplicate: "Marked as a duplicate",
  rejected: "Rejected",
  read_again: "Read again with another layout",
};

/** "line 3 amount" becomes "Line 3 amount". A field we do not know keeps its own words. */
export function fieldLabel(field) {
  if (!field) return "Whole document";
  if (FIELDS[field]) return FIELDS[field];
  if (LAYOUT_SETTINGS[field]) return LAYOUT_SETTINGS[field];
  const line = field.match(/^line (\d+) (\w+)$/);
  if (line && LINE_PARTS[line[2]]) return `Line ${line[1]} ${LINE_PARTS[line[2]]}`;
  const words = field.replaceAll("_", " ");
  return words.charAt(0).toUpperCase() + words.slice(1);
}

const LAYOUT_SETTINGS = {
  shipment_ref: "Shipment number",
  description: "Description",
  amount: "Line amount",
  date_order: "Date order",
  decimal_mark: "Decimal mark",
};

export const outcomeLabel = (outcome) => OUTCOMES[outcome]?.label ?? "Unknown";
export const reasonLabel = (code) => REASONS[code]?.label ?? "Something needs a look";
export const reasonHelp = (code) => REASONS[code]?.help ?? "";
export const acceptLabel = (code) => REASONS[code]?.accept ?? "Accept this";

/** `plural(2, "file")` is "2 files". Pass the plural when it is not just an s. */
export const plural = (count, one, many = `${one}s`) => `${count} ${count === 1 ? one : many}`;

const SYMBOLS = { GBP: "£", EUR: "€", USD: "$" };

/**
 * "1234.5" and "GBP" become "£1,234.50". Works on the text itself, because
 * amounts must never pass through a floating point number.
 */
export function formatMoney(amount, currency = null) {
  if (amount === null || amount === undefined || amount === "") return "No amount";
  const parts = String(amount).match(/^(-?)(\d+)(?:\.(\d+))?$/);
  if (!parts) return String(amount);
  const [, minus, whole, cents = ""] = parts;
  const figure = `${whole.replace(/\B(?=(\d{3})+$)/g, ",")}.${cents.padEnd(2, "0")}`;
  const symbol = SYMBOLS[currency];
  if (symbol) return `${minus}${symbol}${figure}`;
  return currency ? `${minus}${figure} ${currency}` : `${minus}${figure}`;
}

const MONTHS = [
  "January",
  "February",
  "March",
  "April",
  "May",
  "June",
  "July",
  "August",
  "September",
  "October",
  "November",
  "December",
];

/** "2026-04-03" becomes "3 April 2026", with no time zone to shift it by a day. */
export function formatDate(date) {
  if (!date) return "No date";
  const parts = String(date).match(/^(\d{4})-(\d{2})-(\d{2})$/);
  if (!parts || !MONTHS[parts[2] - 1]) return String(date);
  return `${Number(parts[3])} ${MONTHS[parts[2] - 1]} ${parts[1]}`;
}

const MINUTE = 60_000;
const HOUR = 60 * MINUTE;
const DAY = 24 * HOUR;

/** How long since a moment, such as "3 days". Under a minute is "less than a minute". */
export function timeSince(moment, now = Date.now()) {
  const passed = now - new Date(moment).getTime();
  if (Number.isNaN(passed)) return "some time";
  if (passed < MINUTE) return "less than a minute";
  if (passed < HOUR) return plural(Math.floor(passed / MINUTE), "minute");
  if (passed < DAY) return plural(Math.floor(passed / HOUR), "hour");
  return plural(Math.floor(passed / DAY), "day");
}

/** The same, as "3 days ago" or "just now". */
export function timeAgo(moment, now = Date.now()) {
  const since = timeSince(moment, now);
  return since === "less than a minute" ? "just now" : `${since} ago`;
}
