/** Reads and checks CSV text for the mock. Simpler than the server, same answers in shape. */

const MAY_ACCEPT = new Set([
  "date_in_future",
  "shipment_unknown",
  "shipment_of_other_carrier",
  "shipment_already_billed",
  "price_differs",
  "bank_changed",
  "credit_note",
  "same_number_different_content",
]);

export const HEADER_FIELDS = [
  "number",
  "issued_on",
  "currency",
  "subtotal",
  "tax",
  "total",
  "bank_account",
];
const LINE_FIELDS = { shipment_ref: "shipment", description: "description", amount: "amount" };
const OPTIONAL = new Set(["bank_account", "description"]);
const LABELS = {
  number: "invoice number",
  issued_on: "invoice date",
  currency: "currency",
  subtotal: "subtotal",
  tax: "tax",
  total: "total",
  bank_account: "bank details",
};
const MONTHS =
  "January February March April May June July August September October November December".split(" ");

export const reason = (code, message, field = null) => ({
  code,
  message,
  field,
  may_accept: MAY_ACCEPT.has(code),
});

export function decode(bytes, encoding = "utf-8") {
  const text = new TextDecoder(encoding === "cp1252" ? "windows-1252" : "utf-8").decode(
    Uint8Array.from(bytes),
  );
  return text.replace(/^\uFEFF/, "");
}

/** Rows with their number in the file. Returns null when a quote never closes. */
export function parseCsv(text, delimiter) {
  const rows = [];
  let cells = [""];
  let quoted = false;
  const finish = () => {
    rows.push({ number: rows.length + 1, cells });
    cells = [""];
  };
  for (let i = 0; i < text.length; i += 1) {
    const char = text[i];
    const last = cells.length - 1;
    if (quoted) {
      if (char !== '"') cells[last] += char;
      else if (text[i + 1] === '"') {
        cells[last] += '"';
        i += 1;
      } else quoted = false;
    } else if (char === '"' && cells[last] === "") quoted = true;
    else if (char === delimiter) cells.push("");
    else if (char === "\n") finish();
    else if (char !== "\r") cells[last] += char;
  }
  if (quoted) return null;
  if (cells.length > 1 || cells[0]) finish();
  return rows.filter((row) => row.cells.some((cell) => cell.trim()));
}

/** Amounts are counted in whole cents, so sums are exact. */
const toCents = (amount) => Math.round(Number(amount) * 100);
const fromCents = (cents) => (cents / 100).toFixed(2);
const show = (amount) =>
  Number(amount).toLocaleString("en-GB", { minimumFractionDigits: 2, maximumFractionDigits: 2 });

function readAmount(text, mark = ".") {
  const plain = mark === "," ? text.replaceAll(".", "").replace(",", ".") : text.replaceAll(",", "");
  if (!/^-?\d+(\.\d{1,2})?$/.test(plain.trim())) return null;
  return fromCents(toCents(plain));
}

function realDate(year, month, day) {
  const date = new Date(Date.UTC(year, month - 1, day));
  const isReal = date.getUTCMonth() === month - 1 && date.getUTCDate() === day;
  return isReal ? date.toISOString().slice(0, 10) : null;
}

const spoken = (iso) => `${Number(iso.slice(8))} ${MONTHS[Number(iso.slice(5, 7)) - 1]}`;

function readDate(text, order) {
  const iso = text.match(/^(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})$/);
  if (iso) return { value: realDate(+iso[1], +iso[2], +iso[3]) };
  const other = text.match(/^(\d{1,2})[-/.](\d{1,2})[-/.](\d{4})$/);
  if (!other || order === "ymd") return { value: null };
  const [a, b, year] = [+other[1], +other[2], +other[3]];
  const dayFirst = order === "mdy" ? null : realDate(year, b, a);
  const monthFirst = order === "dmy" ? null : realDate(year, a, b);
  if (dayFirst && monthFirst && dayFirst !== monthFirst) {
    return {
      value: null,
      code: "ambiguous_date",
      message: `could be ${spoken(dayFirst)} or ${spoken(monthFirst)}. We do not know which way round this carrier writes dates.`,
    };
  }
  return { value: dayFirst ?? monthFirst };
}

export const numberKey = (number) => (number ?? "").replace(/[\s\-./]/g, "").toUpperCase();
const bankKey = (account) => (account ?? "").replace(/\s/g, "").toUpperCase();

/** One reading for each invoice in the file, or one with the reason it stopped. */
export function readFile(bytes, map) {
  const stopped = (code, message) => [
    { values: {}, lineCount: 0, sources: {}, header: [], rows: [], problems: [reason(code, message)] },
  ];
  if (!map) return stopped("no_column_map", "Nobody has set up how to read this carrier's files yet.");
  const all = parseCsv(decode(bytes, map.encoding), map.delimiter);
  if (all === null) return stopped("unreadable_file", "The file is damaged: its quotes or columns do not match up.");
  if (all.length < 2) return stopped("empty_file", "The file has no invoice rows in it.");

  const [{ cells: header }, ...rows] = all;
  const names = header.map((name) => name.trim().toLowerCase());
  const position = {};
  for (const [field, column] of Object.entries(map.columns)) {
    position[field] = names.indexOf(column.toLowerCase());
    if (position[field] < 0) {
      return stopped(
        "no_column_map",
        `The column "${column}" is missing, so this file does not match the saved layout.`,
      );
    }
  }

  const groups = new Map();
  for (const row of rows) {
    const number = row.cells[position.number]?.trim() ?? "";
    const key = number || `row ${row.number}`;
    groups.set(key, [...(groups.get(key) ?? []), row]);
  }
  return [...groups.values()].map((group) => readInvoice(group, header, position, map));
}

function readInvoice(rows, header, position, map) {
  const reading = { values: {}, lineCount: rows.length, sources: {}, header, rows, problems: [] };

  function take(field, column, row, label) {
    reading.values[field] = null;
    if (position[column] === undefined) return;
    reading.sources[field] = [row.number, position[column] + 1];
    const text = row.cells[position[column]]?.trim() ?? "";
    if (!text) return;
    let found = { value: text };
    if (["amount", "subtotal", "tax", "total"].includes(column)) {
      found = { value: readAmount(text, map.decimal_mark) };
      found.message = "is not an amount we can read safely.";
    } else if (column === "issued_on") {
      found = { message: "is not a date we can read.", ...readDate(text, map.date_order) };
    }
    reading.values[field] = found.value;
    if (found.value === null) {
      reading.problems.push(reason(found.code ?? "bad_value", `The ${label} ${found.message}`, field));
    }
  }

  for (const field of HEADER_FIELDS) {
    const row = rows.find((each) => each.cells[position[field]]?.trim()) ?? rows[0];
    take(field, field, row, LABELS[field]);
  }
  rows.forEach((row, index) => {
    for (const [column, name] of Object.entries(LINE_FIELDS)) {
      take(`line ${index + 1} ${name}`, column, row, `${name} on line ${index + 1}`);
    }
  });
  return reading;
}

/** Typed corrections on top of a reading. Returns null for a field that does not exist. */
export function correct(reading, corrections) {
  const values = { ...reading.values };
  let problems = reading.problems;
  for (const [field, typed] of Object.entries(corrections)) {
    if (!(field in values) || typeof typed !== "string") return null;
    problems = problems.filter((problem) => problem.field !== field);
    const text = typed.trim();
    let value = text || null;
    let message = null;
    if (text && /(amount|total|tax)$/.test(field)) {
      value = readAmount(text);
      message = "is not an amount we can read safely.";
    } else if (text && field === "issued_on") {
      value = readDate(text, "ymd").value;
      message = "is not a date we can read.";
    }
    values[field] = value;
    if (text && value === null) {
      const label = LABELS[field] ?? field;
      problems = [...problems, reason("bad_value", `The ${label} ${message}`, field)];
    }
  }
  // What the file itself said still counts after someone types over it.
  return { ...reading, values, problems, sentBank: reading.values.bank_account };
}

/** Every reason that stands now, in the order the server gives them. */
export function check({ values, lineCount, problems, sentBank }, { carrier, shipments, today }) {
  const found = [];
  const unread = new Set(problems.map((problem) => problem.field));
  const missing = (field, message) => {
    if (values[field] === null && !unread.has(field)) found.push(reason("missing_field", message, field));
  };
  for (const field of HEADER_FIELDS) {
    if (OPTIONAL.has(field)) continue;
    const article = field === "number" ? "There is no invoice number." : `There is no ${LABELS[field]}.`;
    missing(field, article);
  }
  const amounts = [];
  for (let n = 1; n <= lineCount; n += 1) {
    missing(`line ${n} shipment`, `Line ${n} has no shipment number.`);
    missing(`line ${n} amount`, `Line ${n} has no amount.`);
    amounts.push(values[`line ${n} amount`]);
  }

  const { subtotal, tax, total } = values;
  if (subtotal !== null && !amounts.includes(null)) {
    const sum = amounts.reduce((cents, amount) => cents + toCents(amount), 0);
    if (sum !== toCents(subtotal)) {
      const message = `The lines add up to ${show(sum / 100)}, but the subtotal says ${show(subtotal)}.`;
      found.push(reason("lines_do_not_add_up", message, "subtotal"));
    }
  }
  if (subtotal !== null && tax !== null && total !== null) {
    const sum = toCents(subtotal) + toCents(tax);
    if (sum !== toCents(total)) {
      const message = `The subtotal plus tax is ${show(sum / 100)}, but the total says ${show(total)}.`;
      found.push(reason("total_does_not_add_up", message, "total"));
    }
  }
  if (values.issued_on && values.issued_on > today) {
    const message = `The invoice date, ${spoken(values.issued_on)} ${values.issued_on.slice(0, 4)}, is in the future.`;
    found.push(reason("date_in_future", message, "issued_on"));
  }
  if (total !== null && toCents(total) < 0) {
    found.push(reason("credit_note", `The total is ${show(total)}, so this is a credit note.`, "total"));
  }
  const isStrange = (account) => Boolean(account) && bankKey(account) !== bankKey(carrier.bank);
  if (isStrange(values.bank_account) || isStrange(sentBank)) {
    const message = !isStrange(values.bank_account)
      ? "The file came with bank details that are not the ones we have on file."
      : carrier.bank
      ? "The bank details are not the ones we have on file for this carrier."
      : "The invoice has bank details, but we have none on file for this carrier.";
    found.push(reason("bank_changed", message, "bank_account"));
  }
  for (let n = 1; n <= lineCount; n += 1) {
    found.push(...checkLine(n, values, carrier, shipments));
  }
  return [...problems, ...found];
}

function checkLine(n, values, carrier, shipments) {
  const ref = values[`line ${n} shipment`]?.toUpperCase();
  const amount = values[`line ${n} amount`];
  const field = `line ${n} shipment`;
  if (!ref) return [];
  const shipment = shipments.get(ref);
  if (!shipment) {
    return [reason("shipment_unknown", `We have no shipment ${ref}, which is on line ${n}.`, field)];
  }
  if (shipment.carrier !== carrier.id) {
    const message = `Shipment ${ref} on line ${n} does not belong to this carrier.`;
    return [reason("shipment_of_other_carrier", message, field)];
  }
  const found = [];
  if (shipment.billed) {
    const message = `Shipment ${ref} on line ${n} was already billed on another invoice.`;
    found.push(reason("shipment_already_billed", message, field));
  }
  const { currency } = values;
  if (amount !== null && currency && (amount !== shipment.price || currency !== shipment.currency)) {
    const message = `Line ${n} charges ${show(amount)} ${currency}, but the agreed price is ${show(shipment.price)} ${shipment.currency}.`;
    found.push(reason("price_differs", message, `line ${n} amount`));
  }
  return found;
}

const COLUMN_WORDS = {
  number: ["invoice no", "inv no", "invoice number", "bill_nbr", "rechnungsnr."],
  issued_on: ["invoice date", "date", "bill_dt", "datum"],
  currency: ["currency", "cur", "währung"],
  shipment_ref: ["shipment", "job", "load_ref", "sendung"],
  description: ["description", "details", "lane", "leistung"],
  amount: ["line amount", "amount", "line_amt", "betrag"],
  subtotal: ["net", "subtotal", "sub_amt", "zwischensumme"],
  tax: ["vat", "tax", "tax_amt", "mwst"],
  total: ["gross", "total", "amount due", "total_due", "gesamt"],
  bank_account: ["pay to", "bank account", "remit_acct", "bankverbindung"],
};

/** A suggested map, naming what a person still has to choose. */
export function suggest(bytes, { delimiter, encoding } = {}) {
  const firstLine = decode(bytes, "utf-8").split("\n")[0];
  const count = (mark) => firstLine.split(mark).length;
  const best = delimiter ?? [",", ";", "\t", "|"].reduce((a, b) => (count(b) > count(a) ? b : a));
  const garbled = decode(bytes, "utf-8").includes("\uFFFD");
  const letters = encoding ?? (garbled ? "cp1252" : "utf-8");
  const rows = parseCsv(decode(bytes, letters), best) ?? [];
  const header = rows[0]?.cells ?? [];
  const samples = rows.slice(1);

  const columns = {};
  const unsure = [];
  for (const [field, words] of Object.entries(COLUMN_WORDS)) {
    const matches = header.filter((name) => words.includes(name.trim().toLowerCase()));
    if (matches.length === 1) [columns[field]] = matches;
    else if (matches.length > 1 || !OPTIONAL.has(field)) unsure.push(field);
  }

  const cellsOf = (field) =>
    samples.map((row) => row.cells[header.indexOf(columns[field])]?.trim() ?? "").filter(Boolean);
  const dates = cellsOf("issued_on").map((text) => text.split(/[-/.]/).map(Number));
  let order = null;
  if (dates.length && dates.every(([first]) => first > 31)) order = "ymd";
  else if (dates.some(([first]) => first > 12)) order = "dmy";
  else if (dates.some(([, second]) => second > 12)) order = "mdy";
  if (!order) unsure.push("date_order");

  return {
    header,
    sample_rows: samples.slice(0, 5).map((row) => row.cells),
    map: {
      columns,
      date_order: order,
      decimal_mark: cellsOf("amount").some((text) => /,\d{1,2}$/.test(text)) ? "," : ".",
      delimiter: best,
      encoding: letters,
    },
    unsure,
  };
}

/** What is wrong with a map, as a sentence, or null when it can be used. */
export function mapProblem(map, header) {
  if (!map?.columns) return "The layout is missing.";
  const names = Object.values(map.columns);
  if (new Set(names).size !== names.length) return "A column is used for two different things.";
  if (names.some((name) => !header.includes(name))) return "The layout names a column that is not in the file.";
  const absent = Object.keys(COLUMN_WORDS).find(
    (field) => !OPTIONAL.has(field) && !map.columns[field],
  );
  return absent ? "The layout does not say where every value is." : null;
}
