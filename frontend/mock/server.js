/**
 * An in-memory stand-in for the API, for development and tests only.
 * It follows docs/api.md. A file with "fail" in its name gets a 503 the first time.
 */
import { SEED_FILES, makeCarriers, makeShipments } from "./data.js";
import { check, correct, mapProblem, numberKey, readFile, reason, suggest } from "./reading.js";

export const MAX_BYTES = 5 * 1024 * 1024;
const MINUTE = 60_000;
const HOUR = 60 * MINUTE;
const LAYOUT_CODES = ["no_column_map", "carrier_unknown"];
const BANK_CODES = ["bank_changed", "bank_unread"];

class Refused extends Error {
  constructor(status, message) {
    super(message);
    this.status = status;
  }
}

const kindOf = (name) => ({ pdf: "pdf", eml: "email" })[name.split(".").at(-1).toLowerCase()] ?? "csv";

const encode = (body) => (typeof body === "string" ? new TextEncoder().encode(body) : body);

export function createMockApi({ now = Date.now, empty = false } = {}) {
  const carriers = makeCarriers();
  const shipments = makeShipments();
  const files = new Map();
  const documents = new Map();
  const invoices = new Map();
  const failedOnce = new Set();
  let nextId = 1;

  // Any layout a carrier gets has a new id, so a page can tell that it changed.
  const layoutIds = new Map(carriers.filter(({ map }) => map).map(({ id }) => [id, `layout-${id}`]));

  function setLayout(carrierId, map) {
    carrierOf(carrierId).map = map;
    layoutIds.set(carrierId, `layout-${nextId++}`);
  }

  const stamp = (time = now()) => new Date(time).toISOString().replace(/\.\d+Z$/, "Z");
  const carrierOf = (id) => carriers.find((carrier) => carrier.id === id);
  const publicCarrier = (id) => ({ id, name: carrierOf(id)?.name ?? null });

  const earlierFor = (carrierId, number) =>
    [...invoices.values()].find(
      (invoice) =>
        !invoice.replaced && invoice.carrierId === carrierId && numberKey(invoice.values.number) === numberKey(number),
    );

  /** The reasons that stand now, and the loaded invoice with the same number. */
  function judge(carrierId, reading) {
    const carrier = carrierOf(carrierId);
    const isWholeFile = reading.lineCount === 0;
    if (!carrier || isWholeFile) return { reasons: reading.problems, earlier: null, duplicate: false };
    const today = stamp().slice(0, 10);
    const reasons = check(reading, { carrier, shipments, today });
    const earlier = reading.values.number ? earlierFor(carrierId, reading.values.number) : undefined;
    if (!earlier) return { reasons, earlier: null, duplicate: false };
    const isSame =
      !reading.problems.length &&
      earlier.lineCount === reading.lineCount &&
      Object.keys(reading.values).every((field) => reading.values[field] === earlier.values[field]);
    if (isSame) return { reasons: [], earlier, duplicate: true };
    const message = `We already have invoice ${earlier.values.number} from this carrier (record ${earlier.id}), and this one does not match it.`;
    return {
      reasons: [...reasons, reason("same_number_different_content", message, "number")],
      earlier,
      duplicate: false,
    };
  }

  function loadInvoice(carrierId, reading) {
    const earlier = earlierFor(carrierId, reading.values.number);
    if (earlier) earlier.replaced = true;
    const invoice = { id: nextId++, carrierId, values: reading.values, lineCount: reading.lineCount };
    invoices.set(invoice.id, invoice);
    for (let n = 1; n <= reading.lineCount; n += 1) {
      const shipment = shipments.get(reading.values[`line ${n} shipment`]?.toUpperCase());
      if (shipment) shipment.billed = true;
    }
  }

  function outcomeOf(verdict) {
    if (verdict.duplicate) return "duplicate";
    if (verdict.reasons.some(({ code }) => ["unreadable_file", "empty_file"].includes(code))) return "rejected";
    return verdict.reasons.length ? "needs_person" : "loaded";
  }

  function readInto(file) {
    const carrier = carrierOf(file.carrierId);
    const kind = kindOf(file.name);
    const readings = carrier && kind !== "csv"
      ? [{ ...readFile(file.bytes, null)[0], problems: [reason("not_read", "The pretend server only reads CSV files.")] }]
      : carrier
      ? readFile(file.bytes, carrier.map)
      : [
          {
            ...readFile(file.bytes, null)[0],
            problems: [reason("carrier_unknown", `"${file.carrierId}" is not a carrier we know.`, "carrier")],
          },
        ];
    const added = readings.map((reading) => {
      const verdict = judge(file.carrierId, reading);
      const document = {
        id: nextId++,
        file,
        reading,
        outcome: outcomeOf(verdict),
        arrivedWith: verdict.reasons,
        decisions: [],
      };
      if (document.outcome === "loaded") loadInvoice(file.carrierId, reading);
      documents.set(document.id, document);
      return document;
    });
    return {
      file_id: file.id,
      documents: added.map((document) => ({
        id: document.id,
        number: document.reading.values.number ?? null,
        outcome: document.outcome,
        reasons: document.arrivedWith,
      })),
    };
  }

  function addFile(carrierId, name, bytes, receivedAt = stamp()) {
    const file = { id: nextId++, carrierId, name, bytes, receivedAt, attempt: 1 };
    files.set(file.id, file);
    return readInto(file);
  }

  const isWaiting = (document) => document.outcome === "needs_person" && !document.replaced;
  const needsLayout = (document) =>
    document.reading.problems.some(({ code }) => LAYOUT_CODES.includes(code));

  const reasonsNow = (document) =>
    isWaiting(document) ? judge(document.file.carrierId, document.reading) : null;

  const publicEarlier = (verdict) =>
    verdict?.earlier
      ? {
          invoice_id: verdict.earlier.id,
          values: verdict.earlier.values,
          line_count: verdict.earlier.lineCount,
        }
      : null;

  /** Leave a suggestion, as the assistant's own server would. The API has no route for it. */
  function leaveSuggestion(id, { action, why, by, at = stamp() }) {
    documents.get(id).suggestion = { action, why, by, at };
  }

  /** The newest one, unless it says accept and that has to start with a person. */
  function suggestionOf(document, verdict = reasonsNow(document)) {
    const { suggestion = null } = document;
    if (!suggestion || !isWaiting(document)) return null;
    const isHeldBack = ({ code, may_accept: mayAccept }) => !mayAccept || BANK_CODES.includes(code);
    return suggestion.action === "accept" && verdict.reasons.some(isHeldBack) ? null : suggestion;
  }

  function showDocument(document) {
    const { file, reading } = document;
    const verdict = reasonsNow(document);
    return {
      id: document.id,
      outcome: document.outcome,
      duplicate: verdict?.duplicate ?? false,
      file: { id: file.id, name: file.name, received_at: file.receivedAt, kind: kindOf(file.name) },
      carrier: publicCarrier(file.carrierId),
      line_count: reading.lineCount,
      values: document.finalValues ?? reading.values,
      header: reading.header,
      rows: reading.rows,
      sources: reading.sources,
      reasons: verdict?.reasons ?? document.arrivedWith,
      earlier: publicEarlier(verdict),
      needs_layout: isWaiting(document) && needsLayout(document),
      decisions: document.decisions,
      suggestion: suggestionOf(document),
    };
  }

  function listWaiting() {
    return [...documents.values()].filter(isWaiting).map((document) => {
      const { id, file, reading } = document;
      return {
        id,
        carrier: publicCarrier(file.carrierId),
        number: reading.values.number ?? null,
        total: reading.values.total ?? null,
        currency: reading.values.currency ?? null,
        file_name: file.name,
        received_at: file.receivedAt,
        reasons: reasonsNow(document).reasons,
        has_suggestion: suggestionOf(document) !== null,
      };
    });
  }

  function find(map, id) {
    const found = map.get(Number(id));
    if (!found) throw new Refused(404, map === files ? "We cannot find that file." : "We cannot find that invoice.");
    return found;
  }

  function findWaiting(id) {
    const document = find(documents, id);
    if (!isWaiting(document)) throw new Refused(409, "Someone has already decided this one.");
    return document;
  }

  function corrected(document, corrections = {}) {
    if (needsLayout(document)) throw new Refused(422, "This file needs a layout before it can be corrected.");
    const reading = correct(document.reading, corrections);
    if (!reading) throw new Refused(422, "One of the corrected fields is not on this invoice.");
    return { reading, verdict: judge(document.file.carrierId, reading) };
  }

  function decide(document, action, { reading = document.reading, accepted = [], note = "" } = {}) {
    const before = document.reading.values;
    const changes = Object.keys(before)
      .filter((field) => before[field] !== reading.values[field])
      .map((field) => ({ field, from: before[field], to: reading.values[field] }));
    document.decisions.push({ action, changes, accepted, note: note || null, decided_at: stamp() });
    document.finalValues = reading.values;
    document.outcome = action;
  }

  function load(id, { corrections, accepted = [], note = "" }) {
    const document = findWaiting(id);
    const { reading, verdict } = corrected(document, corrections);
    if (accepted.length && !note?.trim()) throw new Refused(422, "Write a note saying why you accept this.");
    const keys = (list) => list.map(({ code, field, message }) => JSON.stringify([code, field, message])).sort();
    const isExact = JSON.stringify(keys(accepted)) === JSON.stringify(keys(verdict.reasons));
    if (!isExact || verdict.reasons.some((item) => !item.may_accept)) {
      return {
        saved: false,
        reasons: verdict.reasons,
        earlier: publicEarlier(verdict),
        suggestion: suggestionOf(document, verdict),
      };
    }
    if (!verdict.duplicate) loadInvoice(document.file.carrierId, reading);
    const action = verdict.duplicate ? "duplicate" : "loaded";
    decide(document, action, { reading, accepted: verdict.reasons, note });
    return { saved: true, document: showDocument(document) };
  }

  function reject(id, { note }) {
    const document = findWaiting(id);
    if (!note?.trim()) throw new Refused(422, "Write a note saying why you reject this.");
    decide(document, "rejected", { note });
    return showDocument(document);
  }

  function layout(id, query) {
    const file = find(files, id);
    const suggestion = suggest(file.bytes, {
      delimiter: query.get("delimiter") ?? undefined,
      encoding: query.get("encoding") ?? undefined,
    });
    return {
      attempt: file.attempt,
      carrier_id: file.carrierId,
      has_layout: Boolean(carrierOf(file.carrierId)?.map),
      ...suggestion,
    };
  }

  function requireMap(file, map) {
    const problem = mapProblem(map, suggest(file.bytes, map ?? {}).header);
    if (problem) throw new Refused(422, problem);
  }

  function preview(id, { map }) {
    const file = find(files, id);
    requireMap(file, map);
    const readings = readFile(file.bytes, map);
    return {
      count: readings.length,
      documents: readings.slice(0, 3).map(({ lineCount, values, problems }) => ({
        line_count: lineCount,
        values,
        problems,
      })),
    };
  }

  function readAgain(id, { attempt, carrier_id: carrierId, map, replaces = null, no_bank_details: hasNoBank }) {
    const file = find(files, id);
    if (attempt !== file.attempt) throw new Refused(409, "Someone has read this file again since you opened it.");
    const current = [...documents.values()].filter((each) => each.file === file && !each.replaced);
    if (!current.every((each) => isWaiting(each) && needsLayout(each))) {
      throw new Refused(409, "This file already gave us invoices, so it cannot be read again.");
    }
    const carrier = carrierOf(carrierId);
    if (!carrier) throw new Refused(422, "Choose a carrier we know.");
    if (map) {
      requireMap(file, map);
      if (!map.columns.bank_account && !hasNoBank) {
        throw new Refused(422, "Please confirm that this file has no bank details.");
      }
      if ((layoutIds.get(carrierId) ?? null) !== replaces) {
        throw new Refused(409, "Someone changed this carrier's layout since you opened this.");
      }
      setLayout(carrierId, map);
    } else if (!carrier.map) throw new Refused(422, "This carrier has no saved layout yet.");
    for (const document of current) {
      document.decisions.push({ action: "read_again", changes: [], accepted: [], note: null, decided_at: stamp() });
      document.replaced = true;
    }
    file.carrierId = carrierId;
    file.attempt += 1;
    return readInto(file);
  }

  function progress() {
    const current = [...documents.values()].filter((document) => !document.replaced);
    const count = (list) => {
      const outcomes = { loaded: 0, needs_person: 0, duplicate: 0, rejected: 0 };
      for (const { outcome } of list) outcomes[outcome] += 1;
      return outcomes;
    };
    const seen = new Map();
    for (const document of current.filter(isWaiting)) {
      for (const code of new Set(reasonsNow(document).reasons.map((item) => item.code))) {
        const perCarrier = seen.get(code) ?? new Map();
        const { carrierId } = document.file;
        perCarrier.set(carrierId, (perCarrier.get(carrierId) ?? 0) + 1);
        seen.set(code, perCarrier);
      }
    }
    const reasons = [...seen].map(([code, perCarrier]) => {
      const [worst, carrierCount] = [...perCarrier].sort((a, b) => b[1] - a[1])[0];
      const total = [...perCarrier.values()].reduce((sum, each) => sum + each, 0);
      return { code, count: total, carrier: publicCarrier(worst), carrier_count: carrierCount };
    });
    return {
      files: files.size,
      documents: current.length,
      outcomes: count(current),
      carriers: carriers.map(({ id }) => ({
        ...publicCarrier(id),
        ...count(current.filter((document) => document.file.carrierId === id)),
      })),
      reasons: reasons.sort((a, b) => b.count - a.count),
    };
  }

  function receive(query, body) {
    const bytes = encode(body ?? "");
    const name = query.get("name");
    const carrierId = query.get("carrier");
    if (!name || !carrierId) throw new Refused(422, "Say which carrier the file is from, and its name.");
    if (bytes.length > MAX_BYTES) throw new Refused(413, "The file is over 5 MB.");
    if (name.includes("fail") && !failedOnce.has(name)) {
      failedOnce.add(name);
      throw new Refused(503, "The database is not answering. Please try again in a moment.");
    }
    return addFile(carrierId, name, bytes);
  }

  function route(method, path, query, body) {
    const sent = () => {
      try {
        return JSON.parse(body);
      } catch {
        throw new Refused(422, "We could not read what was sent.");
      }
    };
    const [, area, id, ...rest] = path.split("/");
    const action = [method, area, id && ":id", ...rest].filter(Boolean).join(" ");
    switch (action) {
      case "GET carriers":
        return { carriers: carriers.map(({ id: key, name }) => ({ id: key, name, layout_id: layoutIds.get(key) ?? null })) };
      case "POST files":
        return receive(query, body);
      case "GET files :id layout":
        return layout(id, query);
      case "POST files :id layout preview":
        return preview(id, sent());
      case "POST files :id read-again":
        return readAgain(id, sent());
      case "GET documents":
        return { documents: listWaiting() };
      case "GET documents :id":
        return showDocument(find(documents, id));
      case "POST documents :id check": {
        const document = findWaiting(id);
        const { reading, verdict } = corrected(document, sent().corrections);
        return {
          values: reading.values,
          reasons: verdict.reasons,
          duplicate: verdict.duplicate,
          earlier: publicEarlier(verdict),
          suggestion: suggestionOf(document, verdict),
        };
      }
      case "POST documents :id load":
        return load(id, sent());
      case "POST documents :id reject":
        return reject(id, sent());
      case "GET progress":
        return progress();
      default:
        throw new Refused(404, "There is nothing here.");
    }
  }

  /** `body` is text or bytes. A download answers with `bytes`, everything else with `body`. */
  function handle({ method = "GET", url, body }) {
    const { pathname, searchParams } = new URL(url, "http://mock");
    const path = pathname.replace(/^\/api/, "");
    try {
      const original = method === "GET" && path.match(/^\/files\/(\d+)\/original$/);
      if (original) {
        const file = find(files, original[1]);
        return { status: 200, bytes: file.bytes, name: file.name };
      }
      return { status: 200, body: structuredClone(route(method, path, searchParams, body)) };
    } catch (error) {
      if (!(error instanceof Refused)) throw error;
      return { status: error.status, body: { error: error.message } };
    }
  }

  if (!empty) {
    for (const seed of SEED_FILES) {
      const isWindows = carrierOf(seed.carrier).map?.encoding === "cp1252";
      // Every letter in the invented German file is a single Latin-1 byte.
      const bytes = isWindows ? Uint8Array.from(seed.text, (char) => char.charCodeAt(0)) : encode(seed.text);
      addFile(seed.carrier, seed.name, bytes, stamp(now() - seed.hoursAgo * HOUR));
      const withNumber = (number) =>
        [...documents.values()].find((each) => each.reading.values.number === number);
      if (seed.decide) {
        const { number, note } = seed.decide;
        const document = withNumber(number);
        load(document.id, { accepted: reasonsNow(document).reasons, note });
      }
      if (seed.suggest) {
        const { number, minutesAgo, ...suggestion } = seed.suggest;
        leaveSuggestion(withNumber(number).id, { ...suggestion, at: stamp(now() - minutesAgo * MINUTE) });
      }
    }
  }

  return { handle, setLayout, leaveSuggestion };
}
