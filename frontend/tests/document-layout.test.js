import { describe, expect, it } from "vitest";

import { choicesFrom, mapFrom, usableColumns, whatLayoutNeeds } from "../src/lib/documentLayout.js";

const layout = {
  header: ["Inv No", "Date", "Cur", "Job", "Details", "Amount", "Net", "VAT", "Total", "Amount Due", "Note", "note", ""],
  map: {
    columns: {
      number: "Inv No",
      issued_on: "Date",
      currency: "Cur",
      shipment_ref: "Job",
      amount: "Amount",
      subtotal: "Net",
      tax: "VAT",
    },
    date_order: null,
    decimal_mark: ".",
    delimiter: ",",
    encoding: "utf-8",
  },
  unsure: ["total", "date_order", "decimal_mark"],
};
const texts = (choices, more) => whatLayoutNeeds({ carrierId: "a", choices, hasNoBank: true, ...more }).map(({ text }) => text);

it("leaves out columns without a name of their own", () => {
  expect(usableColumns(layout.header)).toEqual(layout.header.slice(0, 10));
});

describe("choosing a layout", () => {
  it("fills in the suggestion, but leaves what is unsure open", () => {
    const choices = choicesFrom(layout);
    expect(choices.columns.number).toBe("Inv No");
    expect(choices.columns.total).toBe("");
    // The server suggests a point here, and says it is only a guess.
    expect(choices).toMatchObject({ date_order: "", decimal_mark: "" });
    expect(texts(choices)).toEqual([
      "Choose the total",
      "Choose the date order",
      "Choose the decimal mark",
    ]);
  });

  it("is ready once a person has chosen, and sends only chosen columns", () => {
    const choices = choicesFrom(layout, { columns: { total: "Amount Due" }, date_order: "dmy", decimal_mark: "." });
    expect(texts(choices)).toEqual([]);
    expect(texts(choices, { hasNoBank: false })).toEqual(["Confirm that it has no bank details"]);
    expect(mapFrom(choices, layout.map)).toEqual({
      ...layout.map,
      columns: { ...layout.map.columns, total: "Amount Due" },
      date_order: "dmy",
    });
  });

  it("asks for a carrier, and names a column that is used twice", () => {
    const choices = choicesFrom(layout, { columns: { total: "Net" }, date_order: "dmy", decimal_mark: "." });
    expect(texts(choices, { carrierId: "" })).toEqual(["Choose the carrier", "\u201cNet\u201d is chosen twice"]);
  });
});
