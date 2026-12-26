import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import App from "../src/App.jsx";
import { connectMockApi, openPage } from "./helpers.js";

const NORDWIND = { id: "nordwind-spedition", name: "Nordwind Spedition" };
const EXAMPLE = {
  files: 6,
  documents: 10,
  outcomes: { loaded: 4, needs_person: 4, duplicate: 1, rejected: 1 },
  carriers: [
    { id: "fenland-freight", name: "Fenland Freight", loaded: 0, needs_person: 0, duplicate: 0, rejected: 0 },
    { ...NORDWIND, loaded: 4, needs_person: 3, duplicate: 1, rejected: 0 },
    { id: "new-one", name: null, loaded: 0, needs_person: 1, duplicate: 0, rejected: 1 },
  ],
  reasons: [{ code: "price_differs", count: 4, carrier: NORDWIND, carrier_count: 3 }],
};

function openProgress(progress, options) {
  const server = connectMockApi(options);
  if (progress) server.answer = ({ url }) => url === "/api/progress" && Response.json(progress);
  openPage("/progress");
  render(<App />);
  return server;
}

const cellsOf = (row) => within(row).getAllByRole("cell").map(({ textContent }) => textContent);

describe("how it is going", () => {
  it("shows counts that add up to the documents, for all and for each carrier", async () => {
    const server = openProgress(null, { empty: false });
    const { documents, files } = server.ask("GET", "/progress");
    expect(await screen.findByText(`${documents} invoices from ${files} files so far.`)).toBeTruthy();

    const outcomes = within(screen.getByRole("region", { name: "Where they ended up" }));
    const counts = outcomes.getAllByRole("listitem").map((item) => Number(item.querySelector("strong").textContent));
    expect(counts).toHaveLength(4);
    expect(counts.reduce((sum, count) => sum + count)).toBe(documents);

    const [, ...rows] = within(screen.getByRole("table")).getAllByRole("row");
    const totals = rows.map((row) => {
      const numbers = cellsOf(row).map(Number);
      const total = numbers.pop();
      expect(numbers.reduce((sum, count) => sum + count)).toBe(total);
      return total;
    });
    expect(totals.reduce((sum, count) => sum + count)).toBe(documents);
  });

  it("has a real table, and a carrier with nothing yet does not divide by zero", async () => {
    openProgress(EXAMPLE);
    const table = within(await screen.findByRole("table", { name: "By carrier" }));
    expect(table.getAllByRole("columnheader").map(({ textContent }) => textContent)).toEqual([
      "Carrier",
      "Needs a person",
      "Loaded",
      "Duplicate",
      "Rejected",
      "All",
    ]);
    const row = (name) => table.getByRole("rowheader", { name }).closest("tr");
    expect(cellsOf(row(/^Nordwind Spedition/))).toEqual(["3", "4", "1", "0", "8"]);
    expect(within(row(/^Nordwind Spedition/)).getByText("38% waiting now")).toBeTruthy();
    expect(cellsOf(row(/^Fenland Freight/))).toEqual(["0", "0", "0", "0", "0"]);
    expect(within(row(/^Fenland Freight/)).getByText("Nothing yet")).toBeTruthy();
    expect(row(/^new-one/)).toBeTruthy();
    expect(document.body.textContent).not.toMatch(/NaN|Infinity/);
  });

  it("says that loaded includes the ones a person helped with", async () => {
    openProgress(EXAMPLE);
    expect(await screen.findByText(/Loaded includes the ones a person helped with/)).toBeTruthy();
  });

  it("names the carrier behind most of each reason, for what is waiting now", async () => {
    openProgress(EXAMPLE);
    const reasons = within(await screen.findByRole("region", { name: "What stops them most" }));
    expect(reasons.getByText(/only what is waiting now/)).toBeTruthy();
    const item = within(reasons.getByRole("listitem"));
    expect(item.getByText("The price is not the agreed one")).toBeTruthy();
    expect(item.getByText("4 invoices")).toBeTruthy();
    expect(item.getByText("Nordwind Spedition, 3 of 4")).toBeTruthy();
  });

  it("shows the five most common reasons and says there are more", async () => {
    const codes = ["price_differs", "bank_changed", "missing_field", "bad_value", "credit_note", "empty_file"];
    const reasons = codes.map((code) => ({ code, count: 1, carrier: NORDWIND, carrier_count: 1 }));
    openProgress({ ...EXAMPLE, reasons });
    const section = within(await screen.findByRole("region", { name: "What stops them most" }));
    expect(section.getAllByRole("listitem")).toHaveLength(5);
    expect(section.getByText(/the 5 most common of 6/)).toBeTruthy();
    expect(section.getByRole("link", { name: "See everything that waits" }).getAttribute("href")).toBe("/person");
  });

  it("says so when nothing is waiting", async () => {
    openProgress({
      ...EXAMPLE,
      documents: 4,
      outcomes: { loaded: 4, needs_person: 0, duplicate: 0, rejected: 0 },
      carriers: [{ ...NORDWIND, loaded: 4, needs_person: 0, duplicate: 0, rejected: 0 }],
      reasons: [],
    });
    expect(await screen.findByText("Nothing is waiting for a person right now.")).toBeTruthy();
  });

  it("is friendly before the first file", async () => {
    openProgress();
    expect(await screen.findByRole("heading", { name: "Nothing to count yet" })).toBeTruthy();
    expect(screen.queryByRole("table")).toBeNull();
    expect(within(screen.getByRole("main")).getByRole("link", { name: "Drop files" })).toBeTruthy();
  });

  it("says it is loading, then what went wrong, and tries again", async () => {
    const server = connectMockApi({ empty: false });
    server.isOff = true;
    openPage("/progress");
    render(<App />);
    expect(screen.getByText("Adding it up")).toBeTruthy();
    const problem = await screen.findByRole("alert");
    server.isOff = false;
    await userEvent.click(within(problem).getByRole("button", { name: "Try again" }));
    expect(await screen.findByRole("table")).toBeTruthy();
    await waitFor(() => expect(document.activeElement).toBe(screen.getByRole("heading", { level: 1 })));
  });
});
