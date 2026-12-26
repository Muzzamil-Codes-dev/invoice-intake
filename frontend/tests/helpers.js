import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { vi } from "vitest";

import { createMockApi } from "../mock/server.js";
import { navigate } from "../src/router.jsx";

/**
 * Send the page's fetch calls to the mock API and keep a list of them.
 * `calls` holds `{method, url, body}`. Set `server.isOff = true` to unplug it, and
 * `server.answer = (call) => response or undefined` to answer some calls yourself.
 */
export function connectMockApi(options) {
  const api = createMockApi({ empty: true, ...options });
  const server = { api, calls: [], isOff: false, answer: null };

  vi.stubGlobal("fetch", async (url, { method = "GET", body } = {}) => {
    if (server.isOff) throw new TypeError("Failed to fetch");
    if (url.startsWith("/examples/")) return new Response(readFileSync(resolve("public", `.${url}`)));
    const isBytes = body && typeof body !== "string";
    const sent = isBytes ? new Uint8Array(body) : body;
    const call = { method, url, body: typeof sent === "string" ? JSON.parse(sent) : sent };
    server.calls.push(call);
    const own = await server.answer?.(call);
    if (own) return own;
    const answer = api.handle({ method, url, body: sent });
    return new Response(answer.bytes ?? JSON.stringify(answer.body), { status: answer.status });
  });

  /** Ask the mock directly, without going through the page. */
  server.ask = (method, path, body) =>
    api.handle({ method, url: `/api${path}`, body: body && JSON.stringify(body) }).body;

  return server;
}

/** Go to a page before rendering the app. Skips the question about unsaved changes. */
export const openPage = (path) => navigate(path, { force: true });

const HEADER = "Invoice No,Invoice Date,Currency,Shipment,Description,Line Amount,Net,VAT,Gross,Pay To";

/** A one-line invoice from Harbour Line. It loads unless the shipment or amount is changed. */
export function harbourFile(name, { number = "HL-1", shipment = "NF-20001", amount = "480.00" } = {}) {
  const row = `${number},01/06/2026,GBP,${shipment},Leeds to Hull,${amount},${amount},0.00,${amount},`;
  return new File([`${HEADER}\r\n${row}\r\n`], name, { type: "text/csv" });
}
