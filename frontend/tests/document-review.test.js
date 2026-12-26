import { describe, expect, it } from "vitest";

import {
  compareInvoices,
  correctionsFrom,
  isDecided,
  keepTicks,
  nextWaiting,
  reasonKey,
  showValue,
  splitReasons,
  whatIsNeeded,
} from "../src/lib/documentReview.js";
import { howFarToScroll } from "../src/lib/documentScroll.js";

const reason = (code, field, may_accept = false, message = `${code} ${field}`) => ({
  code,
  field,
  message,
  may_accept,
});
const price = reason("price_differs", "line 1 amount", true);
const total = reason("total_does_not_add_up", "total");

describe("corrections", () => {
  const read = { number: "HL-1", total: null, "line 1 description": "" };

  it("holds only the fields that differ from what was read", () => {
    expect(correctionsFrom(read, { number: "HL-2", total: "120.00" })).toEqual({ number: "HL-2", total: "120.00" });
    expect(correctionsFrom(read, { number: "HL-1", total: "", "line 1 description": " " })).toEqual({});
  });

  it("keeps an emptied field, because that takes the value away", () => {
    expect(correctionsFrom(read, { number: "" })).toEqual({ number: "" });
  });
});

describe("reasons", () => {
  it("puts a reason under its field, and the rest at the top", () => {
    const columns = reason("bad_value", "columns");
    const nowhere = reason("bad_value", null);
    const { byField, wholeDocument } = splitReasons([price, columns, nowhere, total], {
      total: null,
      "line 1 amount": "1.00",
    });
    expect(byField).toEqual({ "line 1 amount": [price], total: [total] });
    expect(wholeDocument).toEqual([columns, nowhere]);
  });

  it("drops a tick when its message changed or its reason is gone", () => {
    const dearer = { ...price, message: "Line 1 charges 150.00" };
    const bank = reason("bank_changed", "bank_account", true);
    const ticks = new Set([reasonKey(price), reasonKey(bank)]);
    expect([...keepTicks(ticks, [dearer, bank])]).toEqual([reasonKey(bank)]);
  });
});

describe("what is still needed", () => {
  const texts = (state) => whatIsNeeded({ ticks: new Set(), note: "", ...state }).map(({ text }) => text);

  it("names what to fix, tick and write", () => {
    const missing = reason("missing_field", "line 2 shipment");
    expect(texts({ reasons: [total, missing, price] })).toEqual([
      "Fix the total",
      "Fill in line 2 shipment",
      "Tick what you accept",
      "Add a note",
    ]);
  });

  it("names a field once, however many reasons it has", () => {
    expect(texts({ reasons: [total, reason("bad_value", "total")] })).toEqual(["Fix the total"]);
  });

  it("needs nothing once everything is ticked and explained", () => {
    const ticks = new Set([reasonKey(price)]);
    expect(texts({ reasons: [price], ticks, note: " " })).toEqual(["Add a note"]);
    expect(texts({ reasons: [price], ticks, note: "Agreed" })).toEqual([]);
    expect(texts({ reasons: [] })).toEqual([]);
  });

  it("says so when an invoice cannot be put right here", () => {
    expect(texts({ reasons: [reason("missing_field", "lines")] })).toEqual(["It has no lines, so it can only be rejected"]);
  });
});

describe("comparing with the first invoice", () => {
  it("lists only the fields that differ, lines included", () => {
    const first = { number: "HL-1", total: "480.00", bank_account: null, "line 1 amount": "480.00" };
    const second = { number: "HL-1", total: "530", bank_account: "", "line 1 amount": "480", "line 2 amount": "50.00" };
    expect(compareInvoices(first, second)).toEqual([
      { field: "total", first: "480.00", second: "530.00" },
      { field: "line 2 amount", first: "Nothing", second: "50.00" },
    ]);
  });
});

it("shows values the way people write them", () => {
  expect(showValue("issued_on", "2026-04-03")).toBe("3 April 2026");
  expect(showValue("line 3 amount", "1234.5")).toBe("1,234.50");
  expect(showValue("line 3 description", "1234.5")).toBe("1234.5");
  expect(showValue("total", null)).toBe("Nothing");
});

it("finds the next one waiting, and starts over at the end", () => {
  const documents = [{ id: 2 }, { id: 5 }, { id: 9 }];
  expect(nextWaiting(documents, 5)).toEqual({ id: 9 });
  expect(nextWaiting(documents, 9)).toEqual({ id: 2 });
  expect(nextWaiting([{ id: 5 }], 5)).toBeNull();
});

it("knows a file that was read again has nothing left to decide", () => {
  expect(isDecided({ outcome: "needs_person", decisions: [] })).toBe(false);
  expect(isDecided({ outcome: "needs_person", decisions: [{ action: "read_again" }] })).toBe(true);
  expect(isDecided({ outcome: "loaded", decisions: [] })).toBe(true);
});

describe("scrolling a cell into its box", () => {
  // The box shows 100 to 300, and its sticky header covers the first 40.
  const box = { start: 100, end: 300, covered: 40 };
  it.each([
    ["in view", { start: 150, end: 180 }, 0],
    ["below", { start: 320, end: 350 }, 50],
    ["above", { start: 60, end: 90 }, -80],
    ["under the header", { start: 110, end: 140 }, -30],
    ["too big to fit, so its start shows", { start: 200, end: 900 }, 60],
  ])("%s", (_, cell, distance) => {
    expect(howFarToScroll(box, cell)).toBe(distance);
  });
});
