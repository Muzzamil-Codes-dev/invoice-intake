import { describe, expect, it, vi } from "vitest";

import * as api from "../src/api.js";
import { connectMockApi } from "./helpers.js";

const answerWith = (body, status) =>
  vi.stubGlobal("fetch", async () => new Response(body, { status }));

describe("errors", () => {
  it("carries the status and the server's own sentence", async () => {
    answerWith('{"error": "Someone has already decided this one."}', 409);
    await expect(api.getDocument(9)).rejects.toMatchObject({
      status: 409,
      message: "Someone has already decided this one.",
      mayRetry: false,
    });
  });

  it("gives a plain sentence when the server is off", async () => {
    vi.stubGlobal("fetch", async () => {
      throw new TypeError("Failed to fetch");
    });
    const error = await api.listDocuments().catch((caught) => caught);
    expect(error).toBeInstanceOf(Error);
    expect(error).toMatchObject({ status: 0, message: api.SERVER_OFF, mayRetry: true });
  });

  it("treats an answer that is not ours as the server being off", async () => {
    answerWith("<html>Bad gateway</html>", 502);
    await expect(api.getProgress()).rejects.toMatchObject({ status: 0, message: api.SERVER_OFF });
  });

  it("never shows an error of another shape as it is", async () => {
    answerWith('{"detail": [{"loc": ["body"]}]}', 422);
    await expect(api.getCarriers()).rejects.toMatchObject({
      status: 422,
      message: "The server could not use what was sent.",
    });
  });

  it("passes on that the caller gave up", async () => {
    connectMockApi();
    const controller = new AbortController();
    controller.abort();
    await expect(api.getCarriers(controller.signal)).rejects.toMatchObject({ name: "AbortError" });
  });
});

describe("every route", () => {
  it("answers through the mock", async () => {
    const { calls } = connectMockApi({ empty: false });
    const { documents } = await api.listDocuments();
    const priced = documents.find((each) => each.number === "HL-2003");
    const unmapped = documents.find((each) => each.carrier.id === "fenland-freight");

    expect((await api.getCarriers()).carriers).toHaveLength(4);
    expect((await api.getProgress()).outcomes.needs_person).toBe(documents.length);

    const { reasons } = await api.checkDocument(priced.id, {});
    const early = await api.loadDocument(priced.id, {});
    expect(early).toEqual({ saved: false, reasons, earlier: null, suggestion: null });
    const loaded = await api.loadDocument(priced.id, { accepted: reasons, note: "Agreed" });
    expect(loaded.document.outcome).toBe("loaded");
    // Only what the contract names is sent, because the server refuses other fields.
    expect(Object.keys(calls.at(-1).body.accepted[0])).toEqual(["code", "field", "message"]);

    const file = (await api.getDocument(unmapped.id)).file;
    const layout = await api.getLayout(file.id, { delimiter: "," });
    expect(layout.unsure).toEqual(["total", "date_order"]);
    const map = {
      ...layout.map,
      columns: { ...layout.map.columns, total: "Amount Due" },
      date_order: "dmy",
    };
    expect((await api.previewLayout(file.id, map)).count).toBe(3);
    const again = await api.readAgain(file.id, {
      attempt: layout.attempt,
      carrierId: layout.carrier_id,
      map,
      noBankDetails: true,
    });
    expect(again.documents.map(({ outcome }) => outcome)).toEqual(["loaded", "loaded", "loaded"]);

    const other = documents.find((each) => each.number === "HL-2005");
    expect((await api.rejectDocument(other.id, { note: "Not ours" })).outcome).toBe("rejected");
    await expect(api.rejectDocument(other.id, { note: "Again" })).rejects.toMatchObject({ status: 409 });
    expect(api.originalUrl(4)).toBe("/api/files/4/original");
  });

  it("does not let an accepted price cover another price", async () => {
    connectMockApi({ empty: false });
    const { documents } = await api.listDocuments();
    const { id, reasons } = documents.find((each) => each.number === "HL-2003");
    const corrections = { "line 1 amount": "700.00", subtotal: "700.00", tax: "0", total: "700.00" };
    const result = await api.loadDocument(id, { corrections, accepted: reasons, note: "Agreed" });
    expect(result.saved).toBe(false);
    expect(result.reasons[0].message).toContain("700.00");
  });
});
