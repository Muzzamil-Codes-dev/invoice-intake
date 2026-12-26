import { describe, expect, it } from "vitest";

import { groupByReason } from "../src/lib/grouping.js";

const waiting = (id, codes, receivedAt = `2026-06-0${id}T09:00:00Z`) => ({
  id,
  received_at: receivedAt,
  reasons: codes.map((code) => ({ code, message: code, field: null, may_accept: false })),
});
const outline = (groups) => groups.map(({ code, documents }) => [code, documents.map(({ id }) => id)]);

describe("grouping by reason", () => {
  it("puts each document once, under its most common reason, as worked out by hand", () => {
    // price_differs is on 1, 2 and 4. bank_changed is on 2 and 3. missing_field is on 4.
    const groups = groupByReason([
      waiting(1, ["price_differs"]),
      waiting(2, ["bank_changed", "price_differs"]),
      waiting(3, ["bank_changed"]),
      waiting(4, ["missing_field", "price_differs"]),
    ]);
    expect(outline(groups)).toEqual([
      ["price_differs", [1, 2, 4]],
      ["bank_changed", [3]],
    ]);
    expect(groups[0].documents.map(({ otherReasons }) => otherReasons)).toEqual([
      [],
      ["bank_changed"],
      ["missing_field"],
    ]);
    expect(groups.map(({ listedAbove }) => listedAbove)).toEqual([0, 1]);
  });

  it("counts a reason once for a document, however many lines it is on", () => {
    const groups = groupByReason([
      waiting(1, ["price_differs", "price_differs", "price_differs"]),
      waiting(2, ["bank_changed"]),
      waiting(3, ["bank_changed"]),
    ]);
    expect(outline(groups)).toEqual([
      ["bank_changed", [2, 3]],
      ["price_differs", [1]],
    ]);
    expect(groups[1].documents[0].otherReasons).toEqual([]);
  });

  it("settles a tie by the words on screen, whatever order they came in", () => {
    // "The bank details are different" comes before "The price is not the agreed one".
    const one = waiting(1, ["price_differs"]);
    const two = waiting(2, ["bank_changed"]);
    const both = waiting(3, ["price_differs", "bank_changed"]);
    const expected = [
      ["bank_changed", [2, 3]],
      ["price_differs", [1]],
    ];
    expect(outline(groupByReason([one, two, both]))).toEqual(expected);
    expect(outline(groupByReason([both, two, one]))).toEqual(expected);
  });

  it("puts the oldest first inside a group", () => {
    const groups = groupByReason([
      waiting(1, ["price_differs"], "2026-06-09T09:00:00Z"),
      waiting(2, ["price_differs"], "2026-06-01T09:00:00Z"),
      waiting(3, ["price_differs"], "2026-06-05T09:00:00Z"),
    ]);
    expect(outline(groups)).toEqual([["price_differs", [2, 3, 1]]]);
  });

  it("still lists a document with no reason left, after the others", () => {
    const groups = groupByReason([waiting(1, []), waiting(2, []), waiting(3, ["bank_changed"])]);
    expect(outline(groups)).toEqual([
      ["bank_changed", [3]],
      [null, [1, 2]],
    ]);
  });

  it("gives no groups for nothing", () => {
    expect(groupByReason([])).toEqual([]);
  });
});
