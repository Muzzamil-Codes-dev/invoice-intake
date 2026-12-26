import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import App from "../src/App.jsx";
import { connectMockApi, openPage } from "./helpers.js";

const HOUR = 3_600_000;
const hoursAgo = (hours) => new Date(Date.now() - hours * HOUR).toISOString();
const reason = (code) => ({ code, message: `About ${code}.`, field: null, may_accept: false });

const waiting = (id, codes, more = {}) => ({
  id,
  carrier: { id: "harbour-line", name: "Harbour Line Haulage" },
  number: `HL-${id}`,
  total: "1200.50",
  currency: "GBP",
  file_name: "june.csv",
  received_at: hoursAgo(50),
  reasons: codes.map(reason),
  ...more,
});

function openPerson(documents) {
  const server = connectMockApi();
  if (documents) server.answer = ({ url }) => url === "/api/documents" && Response.json({ documents });
  openPage("/person");
  render(<App />);
  return server;
}

const group = (name) => screen.findByRole("region", { name });

describe("needs a person", () => {
  it("shows the most common reason first, and each document once with its other reasons named", async () => {
    openPerson([
      waiting(1, ["bank_changed"]),
      waiting(2, ["bank_changed", "price_differs"]),
      waiting(3, ["price_differs"]),
      waiting(4, ["price_differs", "price_differs"]),
    ]);
    const prices = within(await group("The price is not the agreed one"));
    expect(screen.getAllByRole("heading", { level: 2 }).map(({ textContent }) => textContent)).toEqual([
      "The price is not the agreed one",
      "The bank details are different",
    ]);
    expect(prices.getByText("Correct the amount, or accept it if someone agreed to it.")).toBeTruthy();
    expect(prices.getByText("3 invoices")).toBeTruthy();
    expect(prices.getAllByRole("link").map(({ textContent }) => textContent)).toEqual(["HL-2", "HL-3", "HL-4"]);
    expect(prices.getByText("Also: The bank details are different")).toBeTruthy();
    expect(screen.getAllByRole("link", { name: "HL-2" })).toHaveLength(1);

    const bank = within(await group("The bank details are different"));
    expect(bank.getByText("1 invoice")).toBeTruthy();
    expect(bank.getByText("1 more invoice with this is listed above.")).toBeTruthy();
  });

  it("shows the carrier, number, total and wait, and goes to the document with the keyboard", async () => {
    openPerson([waiting(7, ["price_differs"])]);
    const row = within((await screen.findByRole("link", { name: "HL-7" })).closest("li"));
    expect(row.getByText("Harbour Line Haulage")).toBeTruthy();
    expect(row.getByText("£1,200.50")).toBeTruthy();
    expect(row.getByText("Waiting 2 days")).toBeTruthy();

    const link = row.getByRole("link");
    expect(link.getAttribute("href")).toBe("/documents/7");
    link.focus();
    await userEvent.keyboard("{Enter}");
    expect(window.location.pathname).toBe("/documents/7");
  });

  it("has a clear link and plain words when the number, total or carrier name is missing", async () => {
    openPerson([
      waiting(5, ["carrier_unknown"], {
        number: null,
        total: null,
        currency: null,
        file_name: "scan <b>9</b>.csv",
        carrier: { id: "new-one", name: null },
      }),
    ]);
    const link = await screen.findByRole("link", { name: "No invoice number, from scan <b>9</b>.csv" });
    expect(link.getAttribute("href")).toBe("/documents/5");
    const row = within(link.closest("li"));
    expect(row.getByText("No total")).toBeTruthy();
    expect(row.getByText("new-one")).toBeTruthy();
  });

  it("still says what to do when no reason is left", async () => {
    openPerson([waiting(6, [])]);
    const rest = within(await group("Something needs a look"));
    expect(rest.getByText("Open it to see what is left to decide.")).toBeTruthy();
  });

  it("is friendly when nothing waits", async () => {
    openPerson();
    expect(await screen.findByRole("heading", { name: "Nothing is waiting for you" })).toBeTruthy();
    expect(within(screen.getByRole("main")).getByRole("link", { name: "Drop files" }).getAttribute("href")).toBe("/");
  });

  it("says it is loading, then what went wrong, and tries again", async () => {
    const server = connectMockApi({ empty: false });
    server.isOff = true;
    openPage("/person");
    render(<App />);
    expect(screen.getByText("Getting the list")).toBeTruthy();
    const problem = await screen.findByRole("alert");
    expect(within(problem).getByText(/The server is not answering/)).toBeTruthy();

    server.isOff = false;
    await userEvent.click(within(problem).getByRole("button", { name: "Try again" }));
    expect(await screen.findByRole("link", { name: "No invoice number, from june-week-1.csv" })).toBeTruthy();
    expect(screen.queryByRole("alert")).toBeNull();
    // The button is gone, so focus goes to the top of the page and is not lost.
    await waitFor(() => expect(document.activeElement).toBe(screen.getByRole("heading", { level: 1 })));
  });
});
