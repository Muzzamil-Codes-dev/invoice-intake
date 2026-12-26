import { describe, expect, it } from "vitest";

import { documentCount, percent, shareInWords } from "../src/lib/progress.js";

describe("the sums", () => {
  it("adds up the four outcomes of a carrier", () => {
    expect(documentCount({ id: "a", name: "A", loaded: 9, needs_person: 4, duplicate: 1, rejected: 2 })).toBe(16);
  });

  it("gives a share, and none of nothing is 0", () => {
    expect(percent(1, 4)).toBe(25);
    expect(percent(0, 0)).toBe(0);
  });

  it("never rounds a few to none, or nearly all to all", () => {
    expect(shareInWords(0, 0)).toBe("0%");
    expect(shareInWords(0, 8)).toBe("0%");
    expect(shareInWords(1, 3)).toBe("33%");
    expect(shareInWords(1, 400)).toBe("under 1%");
    expect(shareInWords(399, 400)).toBe("over 99%");
    expect(shareInWords(8, 8)).toBe("100%");
  });
});
