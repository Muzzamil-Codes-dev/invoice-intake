import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it } from "vitest";

import App from "../src/App.jsx";
import { navigate } from "../src/router.jsx";
import { connectMockApi, openPage } from "./helpers.js";

const json = (body, status = 200) => new Response(JSON.stringify(body), { status });
const sent = (server, action) => server.calls.filter(({ url }) => url.endsWith(`/${action}`));
const button = (name) => screen.getByRole("button", { name });
const saveButton = () => button("Save the layout and read the file");
const previewButton = () => button("Show the preview");
const FOUND = "We found 3 invoices in this file";
const needs = () => document.querySelector(".doc-needs")?.textContent ?? "";
const choose = (user, label, option) => user.selectOptions(screen.getByLabelText(label), option);

afterEach(() => openPage("/"));

async function openLayout({ carrier = "fenland-freight", text } = {}) {
  const server = connectMockApi({ empty: false });
  let file = server.ask("GET", "/documents").documents.find((each) => each.carrier.id === carrier);
  if (text) {
    const url = `/api/files?carrier=${carrier}&name=new.csv`;
    const [{ id }] = server.api.handle({ method: "POST", url, body: text }).body.documents;
    file = { id };
  }
  openPage(`/documents/${file.id}`);
  render(<App />);
  await screen.findByLabelText("Total");
  await screen.findByRole("option", { name: "Harbour Line Haulage" });
  return { server, id: file.id, user: userEvent.setup() };
}

const noBankDetails = () => screen.getByLabelText("This file has no bank details, and I am fine with that");

async function chooseTheRest(user) {
  await choose(user, "Total", "Amount Due");
  await choose(user, "Date order", "dmy");
  await user.click(noBankDetails());
}

describe("a file with a new layout", () => {
  it("fills in the suggestion, marks what is unsure and shows a sample", async () => {
    await openLayout();
    expect(screen.getByLabelText("Invoice number").value).toBe("Inv No");
    const total = screen.getByLabelText("Total");
    expect(total.value).toBe("");
    expect(document.getElementById(total.getAttribute("aria-describedby")).textContent).toMatch(/We are not sure/);
    await choose(userEvent.setup(), "Total", "Amount Due");
    expect(total.getAttribute("aria-describedby")).toBeNull();
    expect(screen.getByRole("cell", { name: "Ely to Norwich" })).toBeTruthy();
    expect(screen.getByText(/Bank details will not be checked for this carrier/)).toBeTruthy();
  });

  it("cannot be saved while the date order is open", async () => {
    const { user } = await openLayout();
    await choose(user, "Total", "Amount Due");
    expect(previewButton().disabled).toBe(true);
    expect(saveButton().disabled).toBe(true);
    expect(needs()).toMatch(/Choose the date order/);
    await choose(user, "Date order", "dmy");
    expect(previewButton().disabled).toBe(false);
    expect(saveButton().disabled).toBe(true);
    expect(needs()).toMatch(/Look at the preview/);
  });

  it("needs a preview, and a new one after any change", async () => {
    const { user } = await openLayout();
    await chooseTheRest(user);
    await user.click(previewButton());
    expect(await screen.findByText(FOUND)).toBeTruthy();
    const previewed = document.querySelector(".doc-preview");
    expect(within(previewed).getByText("FF-103")).toBeTruthy();
    expect(within(previewed).getByText("4 June 2026")).toBeTruthy();
    expect(saveButton().disabled).toBe(false);

    await choose(user, "Date order", "mdy");
    expect(saveButton().disabled).toBe(true);
    expect(screen.queryByText(FOUND)).toBeNull();
    expect(needs()).toMatch(/Look at the preview/);
  });

  it("ignores a preview that comes back after a change", async () => {
    const { server, user } = await openLayout();
    await chooseTheRest(user);
    let release;
    server.answer = ({ url }) =>
      url.endsWith("/preview") ? new Promise((resolve) => (release = () => resolve(undefined))) : undefined;
    await user.click(previewButton());
    await waitFor(() => expect(release).toBeTruthy());
    await choose(user, "Date order", "mdy");
    await act(async () => release());
    expect(saveButton().disabled).toBe(true);
    expect(screen.queryByText(FOUND)).toBeNull();
  });

  it("saves once, then shows what became of the file", async () => {
    const { server, id, user } = await openLayout();
    await chooseTheRest(user);
    await user.click(previewButton());
    await screen.findByText(FOUND);
    await user.dblClick(saveButton());

    expect(await screen.findByRole("link", { name: "FF-101" })).toBeTruthy();
    expect(screen.getAllByText("Loaded")).toHaveLength(3);
    const calls = sent(server, "read-again");
    expect(calls).toHaveLength(1);
    expect(calls[0].body).toMatchObject({
      attempt: 1,
      carrier_id: "fenland-freight",
      replaces: null,
      no_bank_details: true,
    });
    expect(calls[0].body.map).toMatchObject({ date_order: "dmy", decimal_mark: "." });
    expect(calls[0].body.map.columns.total).toBe("Amount Due");
    expect(calls[0].body.map.columns).not.toHaveProperty("bank_account");
    expect(document.activeElement).toBe(screen.getByRole("heading", { level: 1 }));

    // The old document has nothing left to decide.
    act(() => navigate("/"));
    act(() => navigate(`/documents/${id}`));
    expect(await screen.findByText(/was read again/)).toBeTruthy();
    expect(screen.queryByRole("group", { name: "Decide" })).toBeNull();
  });

  it("gets a new suggestion for another delimiter, and keeps the focus", async () => {
    const { server, user } = await openLayout();
    await choose(user, "What separates the columns", ";");
    await waitFor(() => expect(server.calls.some(({ url }) => url.includes("delimiter=%3B"))).toBe(true));
    await waitFor(() => expect(screen.getByLabelText("Invoice number").value).toBe(""));
    expect(document.activeElement).toBe(screen.getByLabelText("What separates the columns"));
    expect(needs()).toMatch(/Choose the invoice number/);
  });

  it("asks which carrier a file is from, and offers the layout it has", async () => {
    const text = "Invoice No,Invoice Date,Currency,Shipment,Description,Line Amount,Net,VAT,Gross,Pay To\r\nHL-9,2026-06-01,GBP,NF-20006,A to B,150.00,150.00,0.00,150.00,\r\n";
    const { server, user } = await openLayout({ carrier: "who-knows", text });
    expect(screen.getByLabelText("Carrier").value).toBe("");
    expect(needs()).toMatch(/Choose the carrier/);
    expect(screen.queryByRole("button", { name: "Use the saved layout" })).toBeNull();

    await choose(user, "Carrier", "harbour-line");
    expect(screen.getByText(/Saving a new one replaces it/)).toBeTruthy();
    await user.click(button("Use the saved layout"));
    expect(await screen.findByRole("link", { name: "HL-9" })).toBeTruthy();
    expect(sent(server, "read-again")[0].body).toMatchObject({ attempt: 1, carrier_id: "harbour-line", map: null });
  });

  it("needs a clear yes before it saves a layout without bank details", async () => {
    const { user } = await openLayout();
    await chooseTheRest(user);
    await user.click(previewButton());
    await screen.findByText(FOUND);
    expect(saveButton().disabled).toBe(false);
    await user.click(noBankDetails());
    expect(saveButton().disabled).toBe(true);
    expect(needs()).toMatch(/Confirm that it has no bank details/);
  });

  it("names the layout it replaces, so nobody replaces one they did not see", async () => {
    const { server, user } = await openLayout();
    await chooseTheRest(user);
    const map = { columns: {}, date_order: "mdy" };
    server.api.setLayout("fenland-freight", map);
    await user.click(previewButton());
    await screen.findByText(FOUND);
    await user.click(saveButton());
    expect(await screen.findByText(/changed this carrier's layout/)).toBeTruthy();
  });

  it("says so when someone else read the file meanwhile", async () => {
    const { server, user } = await openLayout();
    await chooseTheRest(user);
    await user.click(previewButton());
    await screen.findByText(FOUND);
    server.answer = ({ url }) =>
      url.endsWith("/read-again") ? json({ error: "This file has already been read." }, 409) : undefined;
    await user.click(saveButton());
    expect(await screen.findByText(/This file has already been read/)).toBeTruthy();
    expect(button("Open the latest")).toBeTruthy();
    expect(screen.getByLabelText("Total").value).toBe("Amount Due");
  });

  it("asks before leaving with choices made, and can reject the file", async () => {
    const { user } = await openLayout();
    await choose(user, "Date order", "dmy");
    act(() => navigate("/person"));
    await user.click(button("Stay here"));
    await user.click(button("Reject"));
    const dialog = screen.getByRole("dialog");
    await user.type(within(dialog).getByLabelText("Why do you reject it?"), "Spam");
    await user.click(within(dialog).getByRole("button", { name: "Reject it" }));
    expect(await screen.findByText("Spam")).toBeTruthy();
  });
});

it("says why a layout does not work, until something is changed", async () => {
  const { server, user } = await openLayout();
  await chooseTheRest(user);
  server.answer = ({ url }) =>
    url.endsWith("/preview") ? json({ error: "One column is used for two fields." }, 422) : undefined;
  await user.click(previewButton());
  expect(await screen.findByText("One column is used for two fields.")).toBeTruthy();
  expect(saveButton().disabled).toBe(true);
  await choose(user, "Date order", "mdy");
  expect(screen.queryByText("One column is used for two fields.")).toBeNull();
});
