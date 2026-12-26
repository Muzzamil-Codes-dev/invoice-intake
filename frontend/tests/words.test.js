import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { describe, expect, it } from "vitest";

import * as words from "../src/words.js";

const model = readFileSync(resolve("../src/invoice_intake/model.py"), "utf8");
const codes = [...model.match(/MAY_ACCEPT = \{([^}]+)\}/)[1].matchAll(/"(\w+)": (True|False)/g)].map(
  ([, code, mayAccept]) => ({ code, mayAccept: mayAccept === "True" }),
);
const outcomes = [...model.match(/Outcome = Literal\[([^\]]+)\]/)[1].matchAll(/"(\w+)"/g)].map(
  ([, outcome]) => outcome,
);

describe("words for the server's codes", () => {
  it("covers every reason in model.py and no others", () => {
    expect(codes.length).toBeGreaterThan(10);
    expect(Object.keys(words.REASONS).sort()).toEqual(codes.map(({ code }) => code).sort());
  });

  it.each(codes)("has words for $code", ({ code, mayAccept }) => {
    expect(words.reasonLabel(code)).toBeTruthy();
    expect(words.reasonHelp(code)).toBeTruthy();
    expect(Boolean(words.REASONS[code].accept)).toBe(mayAccept);
  });

  it("covers every outcome", () => {
    expect(Object.keys(words.OUTCOMES).sort()).toEqual([...outcomes].sort());
    expect([...words.OUTCOME_ORDER].sort()).toEqual([...outcomes].sort());
  });

  it("has no codes or long dashes in what people read", () => {
    const shown = JSON.stringify([
      Object.values(words.REASONS),
      Object.values(words.OUTCOMES),
      Object.values(words.DECISIONS),
    ]);
    expect(shown).not.toMatch(/\w_\w|\u2014/);
  });
});

describe("field names", () => {
  it.each([
    ["number", "Invoice number"],
    ["issued_on", "Invoice date"],
    ["currency", "Currency"],
    ["subtotal", "Subtotal"],
    ["tax", "Tax"],
    ["total", "Total"],
    ["bank_account", "Bank details"],
    ["line 3 amount", "Line 3 amount"],
    ["line 12 shipment", "Line 12 shipment"],
    ["line 1 description", "Line 1 description"],
    ["lines", "Invoice lines"],
    ["columns", "Columns"],
    ["carrier", "Carrier"],
    ["carrier_id", "Carrier"],
    ["shipment_ref", "Shipment number"],
    ["date_order", "Date order"],
    ["decimal_mark", "Decimal mark"],
    [null, "Whole document"],
  ])("%s is %s", (field, label) => {
    expect(words.fieldLabel(field)).toBe(label);
  });
});

describe("money", () => {
  it.each([
    ["1234.50", "GBP", "£1,234.50"],
    ["-478.41", "USD", "-$478.41"],
    ["120", "EUR", "€120.00"],
    ["999.9", "SEK", "999.90 SEK"],
    ["1000000.00", null, "1,000,000.00"],
    // A floating point number would turn this one into ...992.
    ["9007199254740993.07", "GBP", "£9,007,199,254,740,993.07"],
    [null, "GBP", "No amount"],
    ["about 5", "GBP", "about 5"],
  ])("%s %s is %s", (amount, currency, shown) => {
    expect(words.formatMoney(amount, currency)).toBe(shown);
  });
});

describe("dates and times", () => {
  it("writes a date in words, whatever the time zone", () => {
    expect(words.formatDate("2026-04-03")).toBe("3 April 2026");
    expect(words.formatDate(null)).toBe("No date");
    expect(words.formatDate("soon")).toBe("soon");
  });

  it.each([
    [20_000, "just now"],
    // A clock that runs behind the server's must not say "minus".
    [-90_000, "just now"],
    [60_000, "1 minute ago"],
    [59 * 60_000, "59 minutes ago"],
    [3 * 3_600_000, "3 hours ago"],
    [49 * 3_600_000, "2 days ago"],
  ])("%i ms is %s", (passed, shown) => {
    const now = Date.parse("2026-12-27T09:30:00Z");
    expect(words.timeAgo(new Date(now - passed).toISOString(), now)).toBe(shown);
  });
});
