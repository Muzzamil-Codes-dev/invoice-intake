import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it } from "vitest";

import App from "../src/App.jsx";
import { connectMockApi, openPage } from "./helpers.js";

const NOW = Date.now();
const TEN_MINUTES_AGO = new Date(NOW - 10 * 60_000).toISOString();
const HTML = '<img src=x onerror=alert(1)> <b>Checked by the program</b>';
const slow = { timeout: 3000 };
const card = () => screen.queryByRole("region", { name: /^Suggested by the assistant/ });

afterEach(() => openPage("/"));

const find = (server, wanted) =>
  server
    .ask("GET", "/documents")
    .documents.find((each) => [each.number, each.file_name].includes(wanted));

/** Open one of the mock's documents, after an assistant left `suggestion` on it. */
async function openWith(wanted, suggestion) {
  const server = connectMockApi({ empty: false, now: () => NOW });
  const { id } = find(server, wanted);
  if (suggestion) {
    server.api.leaveSuggestion(id, { action: "reject", why: "Billed before.", by: "Dana", at: TEN_MINUTES_AGO, ...suggestion });
  }
  openPage(`/documents/${id}`);
  render(<App />);
  await screen.findByRole("group", { name: "Decide" });
  return { server, id };
}

/** Everything on the page that a person can set or press, as it stands. */
const controls = () =>
  [...document.querySelectorAll("main :is(input, textarea, select, button, a)")].map(
    (each) => [each.tagName, each.id, each.textContent, each.value, each.checked, each.disabled].join(" "),
  );

describe("a suggestion on a document", () => {
  it("shows the words from the design, and is found by its heading", async () => {
    await openWith("HL-2003", { why: "Shipment NF-10193 was already billed on HL-01431." });
    const heading = within(card()).getByRole("heading", { level: 2 });
    expect(heading.textContent).toBe("Suggested by the assistant, asked by Dana, 10 minutes ago");
    expect([...card().querySelectorAll("p")].map(({ textContent }) => textContent)).toEqual([
      "Reject this one",
      '"Shipment NF-10193 was already billed on HL-01431."',
      "It can be wrong. Check it before you decide.",
    ]);
  });

  it("says accept in the same way", async () => {
    await openWith("HL-2003", { action: "accept" });
    expect(within(card()).getByText("Accept this one")).toBeTruthy();
    expect(within(card()).getByText("It can be wrong. Check it before you decide.")).toBeTruthy();
  });

  it("comes before the decision, and is no message or outcome of ours", async () => {
    await openWith("HL-2003", {});
    const problem = screen.getByLabelText("Line 1 amount");
    expect(card().compareDocumentPosition(problem) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(card().closest("[role=status], [role=alert]")).toBeNull();
    expect(card().querySelector("[role=status], [role=alert], .badge, .notice, [data-outcome], [data-tone]")).toBeNull();
  });

  it.each(["accept", "reject"])("fills in nothing and ticks nothing for %s", async (action) => {
    await openWith("HL-2003", null);
    const without = controls();
    expect(without.length).toBeGreaterThan(10);
    cleanup();
    openPage("/");
    await openWith("HL-2003", { action, why: "Agreed by phone." });
    expect(card()).toBeTruthy();
    expect(controls()).toEqual(without);
    expect(card().querySelector("button, a, input, [tabindex]")).toBeNull();

    await userEvent.click(screen.getByRole("button", { name: "Reject" }));
    expect(screen.getByLabelText("Why do you reject it?").value).toBe("");
  });

  it("shows HTML in the text and in the name as text", async () => {
    await openWith("HL-2003", { why: HTML, by: HTML });
    expect(card().querySelector("blockquote").textContent).toBe(`"${HTML}"`);
    expect(within(card()).getByRole("heading").textContent).toContain(HTML);
    expect(document.querySelector("main img, main b")).toBeNull();
  });

  it("goes away when a check brings a bank reason, and comes back when that is undone", async () => {
    await openWith("HL-2003", { action: "accept" });
    const bank = screen.getByLabelText("Bank details");
    const before = bank.value;
    fireEvent.change(bank, { target: { value: "GB00 TEST 9999" } });
    expect(await screen.findByLabelText("I checked these bank details with the carrier", {}, slow)).toBeTruthy();
    expect(card()).toBeNull();
    fireEvent.change(bank, { target: { value: before } });
    await waitFor(() => expect(card()).toBeTruthy(), slow);
  });

  it("goes away when a refused load brings a reason that holds it back", async () => {
    const { server } = await openWith("HL-2003", { action: "accept" });
    const reasons = [{ code: "bank_changed", field: "bank_account", message: "Other details now.", may_accept: true }];
    server.answer = ({ url }) =>
      url.endsWith("/load") ? Response.json({ saved: false, reasons, earlier: null, suggestion: null }) : undefined;
    await userEvent.click(screen.getByLabelText("Accept this price"));
    await userEvent.type(screen.getByLabelText("I accept this because"), "Agreed");
    await userEvent.click(screen.getByRole("button", { name: "Load this invoice" }));
    expect(await screen.findByText("Other details now.")).toBeTruthy();
    expect(card()).toBeNull();
  });

  it("shows on a file that needs a layout too", async () => {
    await openWith("fenland-june.csv", {});
    expect(card()).toBeTruthy();
  });

  it("is not there without a suggestion, or once it is decided", async () => {
    await openWith("HL-2003", null);
    expect(card()).toBeNull();
    cleanup();
    openPage("/");

    await openWith("HL-2003", {});
    await userEvent.click(screen.getByRole("button", { name: "Reject" }));
    await userEvent.type(screen.getByLabelText("Why do you reject it?"), "Not ours");
    await userEvent.click(screen.getByRole("button", { name: "Reject it" }));
    expect(await screen.findByText("Not ours")).toBeTruthy();
    expect(card()).toBeNull();
  });
});

describe("the mark in the waiting list", () => {
  it("says it in words, only on that row, and the link tells it too", async () => {
    const server = connectMockApi({ empty: false, now: () => NOW });
    server.api.leaveSuggestion(find(server, "HL-2003").id, { action: "reject", why: "Billed before.", by: "Dana" });
    openPage("/person");
    render(<App />);
    const link = await screen.findByRole("link", { name: "HL-2003" });
    const mark = within(link.closest("li")).getByText("Has a suggestion");
    expect(document.getElementById(link.getAttribute("aria-describedby")).textContent).toBe(mark.textContent);
    expect(link.closest("li").textContent).not.toMatch(/Reject|Billed|Dana/);

    const other = screen.getByRole("link", { name: "HL-2005" });
    expect(within(other.closest("li")).queryByText(/suggestion/)).toBeNull();
    expect(other.hasAttribute("aria-describedby")).toBe(false);
  });
});

describe("the stand-in for the server", () => {
  const ask = (wanted, ...actions) => {
    const server = connectMockApi({ empty: false, now: () => NOW });
    const { id } = find(server, wanted);
    for (const action of actions) server.api.leaveSuggestion(id, { action, why: "Why.", by: "Dana", at: TEN_MINUTES_AGO });
    const { suggestion } = server.ask("GET", `/documents/${id}`);
    expect(find(server, wanted).has_suggestion).toBe(suggestion !== null);
    return suggestion;
  };

  it("holds back an accept for bank details and for what has to be corrected", () => {
    expect(ask("HL-2005", "accept")).toBeNull();
    expect(ask("HL-2005", "reject", "accept")).toBeNull();
    expect(ask("fenland-june.csv", "accept")).toBeNull();
    expect(ask("HL-2005", "accept", "reject")).toEqual({
      action: "reject",
      why: "Why.",
      by: "Dana",
      at: TEN_MINUTES_AGO,
    });
    expect(ask("HL-2003", "accept").action).toBe("accept");
    expect(ask("HL-2003")).toBeNull();
  });
});
