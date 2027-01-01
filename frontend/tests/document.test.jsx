import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { readFileSync } from "node:fs";
import { afterEach, describe, expect, it, vi } from "vitest";

import App from "../src/App.jsx";
import { navigate } from "../src/router.jsx";
import { connectMockApi, harbourFile, openPage } from "./helpers.js";

const NOW = Date.parse("2026-12-27T09:30:00Z");
const json = (body, status = 200) => new Response(JSON.stringify(body), { status });
const sent = (server, action) => server.calls.filter(({ url }) => url.endsWith(`/${action}`));
const marked = () => document.querySelector(".doc-rows [aria-current]");
const button = (name) => screen.getByRole("button", { name });
const loadButton = () => button("Load this invoice");
const needs = () => document.querySelector(".doc-needs")?.textContent ?? "";
const slow = { timeout: 3000 };
const canLoad = () => waitFor(() => expect(loadButton().disabled).toBe(false), slow);

afterEach(() => openPage("/"));

/** Open one of the mock's own documents, picked by its number, file name or carrier. */
async function openDocument(wanted, server = connectMockApi({ empty: false, now: () => NOW })) {
  const found = server
    .ask("GET", "/documents")
    .documents.find((each) => [each.number, each.file_name].includes(wanted));
  openPage(`/documents/${found.id}`);
  render(<App />);
  await screen.findByRole("group", { name: "Decide" });
  return { server, id: found.id, user: userEvent.setup() };
}

/** Send a file of our own and open its first document. */
async function openFile(file, carrier = "harbour-line") {
  const server = connectMockApi({ now: () => NOW });
  const body = new Uint8Array(await file.arrayBuffer());
  server.api.handle({ method: "POST", url: `/api/files?carrier=${carrier}&name=${file.name}`, body });
  return openDocument(file.name, server);
}

const type = (label, value) => fireEvent.change(screen.getByLabelText(label), { target: { value } });

describe("the original", () => {
  it("shows the rows with their own numbers, and marks the cell of the field in focus", async () => {
    await openDocument("HL-2003");
    const table = screen.getByRole("table", { name: /Rows of this invoice/ });
    expect(within(table).getByRole("rowheader").textContent).toBe("3");
    expect(marked()).toBeNull();

    const total = screen.getByLabelText("Total");
    act(() => total.focus());
    expect(marked().textContent).toBe("798.60");
    expect(screen.getByText("Total is in row 3, column Gross")).toBeTruthy();

    // Pointing wins while it lasts, then the field in focus is marked again.
    fireEvent.mouseOver(screen.getByLabelText("Line 1 amount"));
    expect(marked().textContent).toBe("665.50");
    fireEvent.mouseOut(screen.getByLabelText("Line 1 amount"));
    expect(marked().textContent).toBe("798.60");
  });

  it("shows a PDF as lines of text, and says which line a field is in", async () => {
    const { server, id, user } = await openDocument("HL-2003");
    const document = server.ask("GET", `/documents/${id}`);
    const rows = ["Invoice HL-2003", "Total GBP      798.60"].map((line, index) => ({ number: index + 1, cells: [line] }));
    const pdf = { ...document, file: { ...document.file, kind: "pdf" }, header: [], rows, sources: { total: [2, 1] } };
    server.answer = ({ method, url }) =>
      method === "GET" && url === `/api/documents/${id}` ? new Response(JSON.stringify(pdf)) : undefined;
    await user.click(screen.getByRole("link", { name: /Needs a person/ }));
    await user.click((await screen.findAllByRole("link", { name: /HL-2003/ }))[0]);

    act(() => screen.getByLabelText("Total").focus());
    expect(screen.getByText("Total is in line 2")).toBeTruthy();
    expect(marked().textContent).toBe("Total GBP      798.60");
    expect(screen.getByText(/picked out of plain text/)).toBeTruthy();
  });

  it("says that a document nobody could read can only be rejected", async () => {
    await openFile(new File(["%PDF-"], "scan.pdf"));
    expect(screen.getAllByText(/only reads CSV files/).length).toBe(1);
    expect(screen.getAllByText(/It can only be rejected/).length).toBe(1);
  });

  it("scrolls the box, never the page", async () => {
    const intoView = vi.fn();
    Element.prototype.scrollIntoView = intoView;
    await openDocument("HL-2003");
    act(() => screen.getByLabelText("Total").focus());
    expect(intoView).not.toHaveBeenCalled();
    delete Element.prototype.scrollIntoView;
  });

  it("offers the file as it came, and says quietly when a field is not in it", async () => {
    const text = "Inv,Date,Cur,Job,Amount,Net,VAT,Total\r\nX-1,2026-06-01,GBP,NF-1,1.00,1.00,0.00,1.00\r\n";
    const server = connectMockApi({ now: () => NOW });
    const added = server.api.handle({ method: "POST", url: "/api/files?carrier=fenland-freight&name=x.csv", body: text }).body;
    const columns = { number: "Inv", issued_on: "Date", currency: "Cur", shipment_ref: "Job", amount: "Amount", subtotal: "Net", tax: "VAT", total: "Total" };
    const map = { columns, date_order: "ymd", decimal_mark: ".", delimiter: ",", encoding: "utf-8" };
    server.ask("POST", `/files/${added.file_id}/read-again`, { attempt: 1, carrier_id: "fenland-freight", map, no_bank_details: true });
    await openDocument("X-1", server);
    expect(screen.getByRole("link", { name: /Download x\.csv/ }).getAttribute("href")).toBe(
      `/api/files/${added.file_id}/original`,
    );
    const bank = screen.getByLabelText("Bank details");
    const hint = document.getElementById(bank.getAttribute("aria-describedby"));
    expect(hint.textContent).toBe("Not found in the file");
    act(() => bank.focus());
    expect(marked()).toBeNull();
  });

  it("shows text that looks like HTML as text", async () => {
    const description = "<img src=x onerror=alert(1)>";
    const text = (await harbourFile("x.csv", { shipment: "NF-1" }).text()).replace("Leeds to Hull", description);
    await openFile(new File([text], "x.csv"));
    const field = screen.getByDisplayValue(description);
    expect(field.tagName).toBe("INPUT");
    expect(screen.getByRole("cell", { name: "<img src=x onerror=alert(1)>" })).toBeTruthy();
    expect(document.querySelector("img")).toBeNull();
  });
});

describe("problems", () => {
  it("links each problem to its field and says what is still needed", async () => {
    await openDocument("HL-2003");
    const amount = screen.getByLabelText("Line 1 amount");
    const described = amount
      .getAttribute("aria-describedby")
      .split(" ")
      .map((id) => document.getElementById(id).textContent)
      .join(" ");
    expect(described).toMatch(/Line 1 charges 665\.50 GBP/);
    expect(loadButton().disabled).toBe(true);
    expect(needs()).toMatch(/Tick what you accept/);
    expect(needs()).toMatch(/Add a note/);
  });

  it("puts reasons without a field of their own at the top", async () => {
    const server = connectMockApi({ empty: false, now: () => NOW });
    const { id } = server.ask("GET", "/documents").documents.find((each) => each.number === "HL-2003");
    server.answer = ({ method, url }) => {
      if (method !== "GET" || !url.endsWith(`/documents/${id}`)) return undefined;
      const answer = server.ask("GET", `/documents/${id}`);
      const message = "Line 1 has fewer values than the file has columns.";
      return json({ ...answer, reasons: [{ code: "bad_value", field: "columns", message, may_accept: false }] });
    };
    await openDocument("HL-2003", server);
    const summary = screen.getByRole("region", { name: "What to look at" });
    expect(within(summary).getByText(/Line 1 has fewer values/)).toBeTruthy();
    expect(needs()).toMatch(/Fill in the values from the original/);
  });
});

describe("correcting", () => {
  it("checks again after a pause and shows the new reasons", async () => {
    const { server, id } = await openDocument("HL-2003");
    type("Total", "700.00");
    expect(needs()).toMatch(/Checking/);
    expect(loadButton().disabled).toBe(true);
    expect(await screen.findByText(/The subtotal plus tax is 798\.60/, {}, slow)).toBeTruthy();
    expect(sent(server, "check").map(({ body }) => body)).toEqual([{ corrections: { total: "700.00" } }]);
    expect(sent(server, "check")[0].url).toBe(`/api/documents/${id}/check`);
    expect(needs()).toMatch(/Fix the total/);
    expect(screen.getByLabelText("Total").getAttribute("aria-invalid")).toBe("true");
  });

  it("goes to the field when what is needed is pressed", async () => {
    const { user } = await openDocument("HL-2003");
    type("Total", "700.00");
    await user.click(await screen.findByRole("button", { name: "Fix the total" }, slow));
    expect(document.activeElement).toBe(screen.getByLabelText("Total"));
  });

  it("shows what was read, and undoes it", async () => {
    const { server, user } = await openDocument("HL-2003");
    type("Total", "700.00");
    expect(screen.getByText("We read 798.60")).toBeTruthy();
    await user.click(button("Undo Total"));
    expect(screen.getByLabelText("Total").value).toBe("798.60");
    expect(document.activeElement).toBe(screen.getByLabelText("Total"));
    expect(screen.queryByText("We read 798.60")).toBeNull();
    // Undone before the pause was over, so there was nothing to check.
    await new Promise((resolve) => setTimeout(resolve, 500));
    expect(sent(server, "check")).toHaveLength(0);
  });

  it("drops the correction when the original value is typed back", async () => {
    const { server } = await openDocument("HL-2003");
    type("Total", "700.00");
    await screen.findByText(/The subtotal plus tax is/, {}, slow);
    type("Total", "798.60");
    await waitFor(() => expect(screen.queryByText(/The subtotal plus tax is/)).toBeNull(), slow);
    expect(sent(server, "check").at(-1).body).toEqual({ corrections: {} });
    act(() => navigate("/person"));
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("never lets a late answer replace a newer one", async () => {
    const { server } = await openDocument("HL-2003");
    let answerFirst;
    server.answer = ({ url, body }) => {
      if (!url.endsWith("/check") || body.corrections.total !== "1.00") return undefined;
      return new Promise((resolve) => {
        answerFirst = () =>
          resolve(json({ values: {}, duplicate: false, reasons: [{ code: "bad_value", field: "total", message: "Old news.", may_accept: false }] }));
      });
    };
    type("Total", "1.00");
    await waitFor(() => expect(answerFirst).toBeTruthy(), slow);
    type("Total", "2.00");
    await screen.findByText(/but the total says 2\.00/, {}, slow);
    await act(async () => answerFirst());
    expect(screen.queryByText("Old news.")).toBeNull();
    expect(screen.getByText(/but the total says 2\.00/)).toBeTruthy();
  });

  it("offers to try again when the check could not be done", async () => {
    const { server, user } = await openDocument("HL-2003");
    server.isOff = true;
    type("Total", "700.00");
    const problem = await screen.findByRole("alert", {}, slow);
    expect(problem.textContent).toMatch(/could not check/);
    expect(loadButton().disabled).toBe(true);
    server.isOff = false;
    await user.click(within(problem).getByRole("button", { name: "Try again" }));
    expect(await screen.findByText(/The subtotal plus tax is/, {}, slow)).toBeTruthy();
    expect(screen.getByLabelText("Total").value).toBe("700.00");
  });

  it("uses a date input for dates and a decimal keyboard for amounts", async () => {
    await openDocument("HL-2003");
    expect(screen.getByLabelText("Invoice date").type).toBe("date");
    expect(screen.getByLabelText("Total").inputMode).toBe("decimal");
    expect(screen.getByLabelText("Line 1 amount").type).toBe("text");
  });
});

describe("accepting", () => {
  const PRICE = "Accept this price";

  it("resets a tick when its message changes", async () => {
    const { user } = await openDocument("HL-2003");
    await user.click(screen.getByLabelText(PRICE));
    type("Line 1 amount", "700.00");
    await screen.findByText(/Line 1 charges 700\.00/, {}, slow);
    expect(screen.getByLabelText(PRICE).checked).toBe(false);
  });

  it("keeps a tick whose message is the same", async () => {
    const { user } = await openDocument("HL-2003");
    await user.click(screen.getByLabelText(PRICE));
    type("Total", "700.00");
    await screen.findByText(/The subtotal plus tax is/, {}, slow);
    expect(screen.getByLabelText(PRICE).checked).toBe(true);
  });

  it("loads once on a double click, sends the reasons word for word and links to the next", async () => {
    const { server, id, user } = await openDocument("HL-2003");
    const { reasons } = server.ask("GET", `/documents/${id}`);
    await user.click(screen.getByLabelText(PRICE));
    await user.type(screen.getByLabelText("I accept this because"), "Agreed by phone");
    await canLoad();
    await user.dblClick(loadButton());

    expect(await screen.findByText(/It is in the invoice records/)).toBeTruthy();
    expect(sent(server, "load")).toHaveLength(1);
    expect(sent(server, "load")[0].body).toEqual({
      corrections: {},
      accepted: reasons.map(({ code, field, message }) => ({ code, field, message })),
      note: "Agreed by phone",
    });
    expect(document.activeElement).toBe(screen.getByRole("heading", { level: 1 }));
    expect(await screen.findByRole("link", { name: /^Next: / })).toBeTruthy();
    expect(await screen.findByRole("link", { name: "Needs a person (7 waiting)" })).toBeTruthy();
    // Nothing is unsaved any more.
    act(() => navigate("/person"));
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("says that new bank details are accepted for this invoice only", async () => {
    await openDocument("HL-2005");
    expect(screen.getByText(/covers this invoice only/)).toBeTruthy();
    expect(screen.getByLabelText("I checked these bank details with the carrier")).toBeTruthy();
  });

  it("keeps what was typed and shows the new reasons when nothing was saved", async () => {
    const { server, user } = await openDocument("HL-2003");
    const reasons = [{ code: "price_differs", field: "line 1 amount", message: "The agreed price is 1.00 now.", may_accept: true }];
    server.answer = ({ url }) => (url.endsWith("/load") ? json({ saved: false, reasons }) : undefined);
    type("Line 1 description", "Leeds to Deal");
    await user.click(screen.getByLabelText(PRICE));
    await user.type(screen.getByLabelText("I accept this because"), "Agreed");
    await canLoad();
    await user.click(loadButton());

    expect(await screen.findByText(/Nothing was loaded/)).toBeTruthy();
    expect(screen.getByText("The agreed price is 1.00 now.")).toBeTruthy();
    expect(screen.getByLabelText(PRICE).checked).toBe(false);
    expect(screen.getByLabelText("Line 1 description").value).toBe("Leeds to Deal");
    expect(screen.getByLabelText("I accept this because").value).toBe("Agreed");
  });

  it("keeps what was typed when it was decided meanwhile, and opens the latest", async () => {
    const { server, id, user } = await openDocument("HL-2003");
    await user.click(screen.getByLabelText(PRICE));
    await user.type(screen.getByLabelText("I accept this because"), "Agreed");
    server.ask("POST", `/documents/${id}/reject`, { note: "Not ours" });
    await user.click(loadButton());

    expect(await screen.findByText(/Someone has already decided this one/)).toBeTruthy();
    expect(screen.getByLabelText("I accept this because").value).toBe("Agreed");
    expect(loadButton().disabled).toBe(true);
    await user.click(button("Open the latest"));
    expect(await screen.findByText("Not ours")).toBeTruthy();
    expect(screen.queryByLabelText("Total")).toBeNull();
  });
});

describe("leaving", () => {
  it("asks first while something is unsaved", async () => {
    const { user } = await openDocument("HL-2003");
    act(() => type("Total", "700.00"));
    act(() => navigate("/person"));
    expect(screen.getByRole("dialog", { name: "Leave without saving?" })).toBeTruthy();
    await user.click(button("Stay here"));
    expect(screen.getByLabelText("Total").value).toBe("700.00");
  });

  it("asks for a tick or a note alone too", async () => {
    const { user } = await openDocument("HL-2003");
    await user.type(screen.getByLabelText("I accept this because"), "x");
    act(() => navigate("/person"));
    await user.click(button("Stay here"));
    await user.clear(screen.getByLabelText("I accept this because"));
    await user.click(screen.getByLabelText("Accept this price"));
    act(() => navigate("/person"));
    expect(screen.getByRole("dialog")).toBeTruthy();
    await user.click(button("Stay here"));
  });
});

describe("an invoice we may already have", () => {
  it("shows how the two differ and what loading does", async () => {
    await openDocument("HL-2001");
    const region = screen.getByRole("region", { name: "How it differs from the first one" });
    const row = within(region).getByRole("row", { name: /^Total / });
    expect(row.textContent).toContain("576.00");
    expect(row.textContent).toContain("636.00");
    expect(within(region).queryByRole("row", { name: /^Currency/ })).toBeNull();
    expect(region.textContent).toMatch(/kept and marked as replaced/);
  });

  it("compares with the other invoice once the number is changed", async () => {
    const { server, id } = await openDocument("HL-2001");
    const first = server.ask("GET", `/documents/${id}`).earlier;
    const { earlier } = server.ask("POST", `/documents/${id}/check`, { corrections: { number: "HL-2020" } });
    expect(earlier.invoice_id).not.toBe(first.invoice_id);
    type("Invoice number", "HL-2020");
    await screen.findByText(/We already have invoice HL-2020/, {}, slow);
    const table = within(screen.getByRole("region", { name: "Differences" }));
    const shown = table.getByRole("row", { name: /^Line 1 shipment/i });
    expect(within(shown).getAllByRole("cell")[0].textContent).toBe(earlier.values["line 1 shipment"]);
    expect(first.values["line 1 shipment"]).not.toBe(earlier.values["line 1 shipment"]);
  });

  it("files a duplicate with one button and accepts nothing", async () => {
    const { server, id, user } = await openFile(harbourFile("one.csv", { shipment: "NF-1" }));
    const copy = new Uint8Array(await harbourFile("two.csv", { shipment: "NF-1" }).arrayBuffer());
    server.api.handle({ method: "POST", url: "/api/files?carrier=harbour-line&name=two.csv", body: copy });
    const other = server.ask("GET", "/documents").documents.find((each) => each.file_name === "two.csv");
    const { reasons } = server.ask("GET", `/documents/${id}`);
    server.ask("POST", `/documents/${id}/load`, { corrections: {}, accepted: reasons, note: "Fine" });

    act(() => openPage(`/documents/${other.id}`));
    expect(await screen.findByText(/loaded from another file since/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Load this invoice" })).toBeNull();
    await user.click(button("File it as a duplicate"));
    expect(await screen.findByText(/nothing was added/)).toBeTruthy();
    expect(sent(server, "load")[0].body).toEqual({ corrections: {}, accepted: [], note: "" });
    expect(screen.getByText(/Nothing else is waiting/)).toBeTruthy();
  });
});

describe("rejecting", () => {
  it("asks for a note first", async () => {
    const { server, user } = await openDocument("HL-2003");
    await user.click(button("Reject"));
    const dialog = screen.getByRole("dialog", { name: "Reject this one?" });
    await user.click(within(dialog).getByRole("button", { name: "Reject it" }));
    expect(within(dialog).getByText(/Write a note first/)).toBeTruthy();
    expect(sent(server, "reject")).toHaveLength(0);

    await user.type(within(dialog).getByLabelText("Why do you reject it?"), "Not ours");
    await user.dblClick(within(dialog).getByRole("button", { name: "Reject it" }));
    expect(await screen.findByText(/Nothing was added to the invoice records/)).toBeTruthy();
    expect(sent(server, "reject").map(({ body }) => body)).toEqual([{ note: "Not ours" }]);
    expect(document.activeElement).toBe(screen.getByRole("heading", { level: 1 }));
  });
});

describe("a decided document", () => {
  it("is read only and says what was changed, accepted and noted", async () => {
    const { server, user } = await openDocument("HL-2003");
    type("Line 1 description", "Leeds to Deal");
    await user.click(screen.getByLabelText("Accept this price"));
    await user.type(screen.getByLabelText("I accept this because"), "Agreed by phone");
    await canLoad();
    await user.click(loadButton());
    const decision = await screen.findByRole("region", { name: "What was decided" });

    expect(decision.textContent).toMatch(/Line 1 description.*Leeds to Dover.*Leeds to Deal/);
    expect(decision.textContent).toMatch(/Line 1 charges 665\.50 GBP/);
    expect(decision.textContent).toMatch(/Agreed by phone/);
    expect(decision.querySelector("time").dateTime).toBe("2026-12-27T09:30:00Z");
    expect(screen.queryByRole("textbox")).toBeNull();
    expect(screen.queryByRole("group", { name: "Decide" })).toBeNull();
    expect(server.calls.length).toBeGreaterThan(0);
  });
});

describe("a long invoice", () => {
  it("shows all 300 lines and keeps the buttons on screen", async () => {
    const header = "Invoice No,Invoice Date,Currency,Shipment,Description,Line Amount,Net,VAT,Gross,Pay To";
    const rows = Array.from({ length: 300 }, (_, n) => `BIG-1,01/06/2026,GBP,NF-9${n},Leg ${n},1.00,300.00,0.00,300.00,`);
    await openFile(new File([[header, ...rows].join("\r\n")], "big.csv"));
    expect(screen.getByLabelText("Line 300 amount").value).toBe("1.00");
    expect(needs()).toMatch(/Tick what you accept/);
    const bar = screen.getByRole("group", { name: "Decide" });
    expect(within(bar).getByRole("button", { name: "Load this invoice" })).toBeTruthy();
    expect(within(bar).getByRole("button", { name: "Reject" })).toBeTruthy();
    expect(bar.className).toBe("doc-bar");
    const css = readFileSync("src/styles/document.css", "utf8");
    expect(css).toMatch(/\.doc-bar \{[^}]*position: sticky;[^}]*bottom: 0;/);
    // The browser keeps this much room free when it scrolls to the field in focus.
    expect(css).toMatch(/scroll-padding-bottom: calc\(var\(--doc-bar-height/);
  }, 20_000);
});

describe("when it cannot be opened", () => {
  it("says so for an address that leads nowhere", async () => {
    connectMockApi();
    openPage("/documents/999");
    render(<App />);
    const problem = await screen.findByRole("alert");
    expect(problem.textContent).toMatch(/cannot find that invoice/);
    expect(within(problem).queryByRole("button", { name: "Try again" })).toBeNull();
  });

  it("tries again when the server was off", async () => {
    const server = connectMockApi({ empty: false, now: () => NOW });
    const [{ id }] = server.ask("GET", "/documents").documents;
    server.isOff = true;
    openPage(`/documents/${id}`);
    render(<App />);
    const problem = await screen.findByRole("alert");
    server.isOff = false;
    await userEvent.click(within(problem).getByRole("button", { name: "Try again" }));
    expect(await screen.findByRole("group", { name: "Decide" })).toBeTruthy();
  });
});

it("shows the invoice we have when the number is corrected to its number", async () => {
  const { user } = await openDocument("HL-2003");
  const title = "How it differs from the first one";
  expect(screen.queryByRole("heading", { name: title })).toBeNull();
  const number = screen.getByLabelText("Invoice number");
  await user.clear(number);
  await user.type(number, "HL-2001");
  expect(await screen.findByRole("heading", { name: title }, slow)).toBeTruthy();
});

it("writes the date out, because a date box can show day and month either way round", async () => {
  await openDocument("HL-2003");
  const date = screen.getByLabelText("Invoice date");
  fireEvent.change(date, { target: { value: "2026-04-03" } });
  const written = screen.getByText("3 April 2026");
  expect(date.getAttribute("aria-describedby")).toContain(written.id);
});

describe("ways past a person that a review found", () => {
  const tick = () => screen.getByLabelText("I checked these bank details with the carrier");

  it("takes back the tick when the bank details under it are changed", async () => {
    const { user } = await openDocument("HL-2005");
    await user.click(tick());
    expect(tick().checked).toBe(true);
    await user.type(screen.getByLabelText("Bank details"), "9");
    expect(tick().checked).toBe(false);
    await waitFor(() => expect(needs()).toMatch(/Tick what you accept/), slow);
  });

  const lose = (server, action) => {
    let isLost = false;
    server.answer = ({ method, url, body }) => {
      if (isLost || !url.endsWith(`/${action}`)) return undefined;
      isLost = true;
      server.api.handle({ method, url, body: JSON.stringify(body) });
      throw new TypeError("Failed to fetch");
    };
  };

  async function acceptThePrice(user) {
    await user.click(screen.getByLabelText("Accept this price"));
    await user.type(screen.getByLabelText("I accept this because"), "Agreed");
    await canLoad();
  }

  it("shows that it was loaded, even when the answer got lost", async () => {
    const { server, user } = await openDocument("HL-2003");
    await acceptThePrice(user);
    lose(server, "load");
    await user.click(loadButton());
    expect(await screen.findByText("It is in the invoice records.")).toBeTruthy();
    expect(sent(server, "load")).toHaveLength(1);
  });

  it("shows that it was rejected, even when the answer got lost", async () => {
    const { server, user } = await openDocument("HL-2003");
    await user.click(button("Reject"));
    const dialog = within(screen.getByRole("dialog"));
    await user.type(dialog.getByLabelText("Why do you reject it?"), "Not ours");
    lose(server, "reject");
    await user.click(dialog.getByRole("button", { name: "Reject it" }));
    expect(await screen.findByText("Nothing was added to the invoice records.")).toBeTruthy();
  });

  it("does not claim to know when the server stays silent", async () => {
    const { server, user } = await openDocument("HL-2003");
    await acceptThePrice(user);
    server.isOff = true;
    await user.click(loadButton());
    expect(await screen.findByText("We do not know if it was loaded")).toBeTruthy();
    expect(screen.queryByText("It was not loaded")).toBeNull();
  });
});

it("never lets a button that cannot be used light up under the pointer", () => {
  const css = readFileSync("src/styles/base.css", "utf8");
  const hovers = css.match(/^\.button.*:hover.*$/gm);
  expect(hovers.length).toBeGreaterThan(2);
  for (const line of hovers) expect(line).toContain(':not(:disabled, [aria-disabled="true"]):hover');
});
